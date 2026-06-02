"""
Price Anomaly Detection & Slack Alert System

Reads the Gold Delta table, compares consecutive-day avg_prices per
commodity × mandi, and fires a Slack webhook when any pair changes by >20%.

Run standalone:
    python scripts/send_alert.py
"""

import os
import json
import logging
from datetime import datetime, timedelta, date
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("send_alert")

DATA_DIR           = Path(os.getenv("DATA_DIR", "./data"))
GOLD_PATH          = DATA_DIR / "gold" / "mandi_gold"
ALERTS_DIR         = DATA_DIR / "alerts"
SLACK_WEBHOOK_URL  = os.getenv("SLACK_WEBHOOK_URL", "")
ANOMALY_THRESHOLD  = 0.20   # 20 % price change


# ─────────────────────────────────────────────────────────────────────────────
# Gold Layer Reader
# ─────────────────────────────────────────────────────────────────────────────
def read_gold_data():
    """
    Load Gold Delta table as a pandas DataFrame.
    Tries the lightweight `deltalake` reader first (no JVM required),
    then falls back to PySpark if unavailable.
    """
    import pandas as pd

    path_str = str(GOLD_PATH)

    if not GOLD_PATH.exists():
        raise FileNotFoundError(
            f"Gold table not found at {GOLD_PATH}. "
            "Run spark_transform.py first."
        )

    # --- Attempt 1: deltalake (Rust-based, no Java) -------------------------
    try:
        from deltalake import DeltaTable
        dt  = DeltaTable(path_str)
        df  = dt.to_pandas()
        df["price_date"] = pd.to_datetime(df["price_date"])
        logger.info(f"Read {len(df):,} rows from Gold (deltalake).")
        return df
    except ImportError:
        logger.debug("deltalake not installed; trying PySpark …")
    except Exception as exc:
        logger.warning(f"deltalake read failed ({exc}); trying PySpark …")

    # --- Attempt 2: PySpark + Delta Lake ------------------------------------
    try:
        from pyspark.sql import SparkSession
        from delta import configure_spark_with_delta_pip

        ivy_home = os.getenv("IVY_HOME", "/opt/spark/ivy")

        builder = (
            SparkSession.builder
            .appName("MandiAlertReader")
            .master("local[2]")
            .config("spark.sql.extensions",
                    "io.delta.sql.DeltaSparkSessionExtension")
            .config("spark.sql.catalog.spark_catalog",
                    "org.apache.spark.sql.delta.catalog.DeltaCatalog")
            .config("spark.driver.memory", "1g")
            .config("spark.driver.host", "127.0.0.1")
            .config("spark.driver.bindAddress", "127.0.0.1")
            .config("spark.ui.enabled", "false")
            .config("spark.driver.extraJavaOptions",
                    f"-Divy.home={ivy_home}")
        )
        spark = configure_spark_with_delta_pip(builder).getOrCreate()
        spark.sparkContext.setLogLevel("ERROR")

        df = spark.read.format("delta").load(path_str).toPandas()
        spark.stop()

        df["price_date"] = pd.to_datetime(df["price_date"])
        logger.info(f"Read {len(df):,} rows from Gold (PySpark).")
        return df

    except Exception as exc:
        logger.error(f"PySpark read also failed: {exc}")
        raise


# ─────────────────────────────────────────────────────────────────────────────
# Anomaly Detection
# ─────────────────────────────────────────────────────────────────────────────
def detect_anomalies(df) -> list[dict]:
    """
    Compare the most-recent day vs the day before for each commodity × mandi.
    Returns a list of anomaly dicts for rows where |price_change| > THRESHOLD.
    """
    import pandas as pd

    df = df.copy()
    df["price_date"] = pd.to_datetime(df["price_date"]).dt.date

    all_dates = sorted(df["price_date"].unique(), reverse=True)
    if len(all_dates) < 2:
        logger.info("Fewer than 2 dates in Gold table; skipping comparison.")
        return []

    latest_date = all_dates[0]
    prev_date   = all_dates[1]

    logger.info(f"Comparing {prev_date} → {latest_date}")

    key_cols   = ["commodity", "mandi", "state"]
    today_df   = df[df["price_date"] == latest_date][key_cols + ["avg_price"]].copy()
    yest_df    = df[df["price_date"] == prev_date][key_cols + ["avg_price"]].copy()

    merged = today_df.merge(
        yest_df,
        on=key_cols,
        suffixes=("_today", "_yesterday"),
    )

    if merged.empty:
        logger.info("No overlapping commodity-mandi pairs between the two dates.")
        return []

    merged["price_change_pct"] = (
        (merged["avg_price_today"] - merged["avg_price_yesterday"])
        / merged["avg_price_yesterday"]
    )

    anomalies = merged[merged["price_change_pct"].abs() > ANOMALY_THRESHOLD].copy()
    anomalies["price_change_pct_display"] = (anomalies["price_change_pct"] * 100).round(2)
    anomalies["compare_from"]             = str(prev_date)
    anomalies["compare_to"]               = str(latest_date)

    logger.info(f"Found {len(anomalies)} anomalies (>{ANOMALY_THRESHOLD:.0%} change).")
    return anomalies.to_dict("records")


# ─────────────────────────────────────────────────────────────────────────────
# Slack Notification
# ─────────────────────────────────────────────────────────────────────────────
def send_slack_alert(anomalies: list[dict]) -> bool:
    """Send a formatted Block Kit message to the configured Slack webhook."""
    import requests as http

    if not SLACK_WEBHOOK_URL:
        logger.warning("SLACK_WEBHOOK_URL not set — skipping Slack notification.")
        return False

    # Build commodity list (cap at 10 to stay within Slack message limits)
    lines: list[str] = []
    for a in anomalies[:10]:
        pct   = a["price_change_pct_display"]
        arrow = "📈" if pct > 0 else "📉"
        badge = "🚨" if abs(pct) > 30 else "⚠️"
        lines.append(
            f"• {badge} *{a['commodity'].title()}* @ {a['mandi'].title()}, "
            f"{a['state'].title()}\n"
            f"  {arrow} ₹{a['avg_price_yesterday']:.0f} → ₹{a['avg_price_today']:.0f} "
            f"({'+' if pct > 0 else ''}{pct:.1f}%)"
        )

    overflow = len(anomalies) - 10
    if overflow > 0:
        lines.append(f"_… and {overflow} more_")

    body = {
        "blocks": [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": "🌾 Mandi Price Alert — Significant Price Movements",
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*{len(anomalies)} commodity{'ies' if len(anomalies) != 1 else 'y'}* "
                        f"with >20% price change detected "
                        f"({anomalies[0]['compare_from']} → {anomalies[0]['compare_to']}):\n\n"
                        + "\n".join(lines)
                    ),
                },
            },
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": (
                            f"🕐 {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')} | "
                            "Indian Agricultural Price Intelligence Pipeline"
                        ),
                    }
                ],
            },
        ]
    }

    try:
        resp = http.post(SLACK_WEBHOOK_URL, json=body, timeout=10)
        resp.raise_for_status()
        logger.info("Slack alert delivered ✓")
        return True
    except http.exceptions.RequestException as exc:
        logger.error(f"Slack delivery failed: {exc}")
        return False


# ─────────────────────────────────────────────────────────────────────────────
# Audit Log
# ─────────────────────────────────────────────────────────────────────────────
def log_anomalies(anomalies: list[dict]) -> None:
    """Persist anomaly records to data/alerts/ for audit trail and dashboard use."""
    ALERTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp    = datetime.utcnow().strftime("%Y-%m-%d")
    log_file = ALERTS_DIR / f"anomalies_{stamp}.json"

    with open(log_file, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "generated_at":    datetime.utcnow().isoformat() + "Z",
                "anomaly_count":   len(anomalies),
                "threshold_pct":   ANOMALY_THRESHOLD * 100,
                "anomalies":       anomalies,
            },
            fh,
            indent=2,
            default=str,
        )
    logger.info(f"Anomaly log saved: {log_file}")


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def check_and_alert() -> None:
    """
    Main entry point — called by the Airflow PythonOperator and CLI.
    Reads Gold, detects anomalies, logs them, and optionally sends Slack alert.
    """
    logger.info("Starting price anomaly detection …")

    try:
        df = read_gold_data()
    except FileNotFoundError as exc:
        logger.error(exc)
        print("No anomalies detected (Gold layer unavailable — run spark_transform.py first)")
        return
    except Exception as exc:
        logger.error(f"Cannot read Gold layer: {exc}")
        print("No anomalies detected (read error)")
        return

    anomalies = detect_anomalies(df)

    if not anomalies:
        print("No anomalies detected")
        return

    log_anomalies(anomalies)

    slack_sent = send_slack_alert(anomalies)

    # ── Console summary table ──────────────────────────────────────────────
    if slack_sent:
        print(f"Alert sent — {len(anomalies)} anomaly(ies) detected")
    else:
        print(f"Alert logged (Slack disabled) — {len(anomalies)} anomaly(ies) detected")

    header = f"\n{'Commodity':<14} {'Mandi':<14} {'State':<14} {'Prev ₹':>9} {'Curr ₹':>9} {'Change':>8}"
    print(header)
    print("─" * len(header))
    for a in sorted(anomalies, key=lambda x: abs(x["price_change_pct"]), reverse=True)[:15]:
        sign = "+" if a["price_change_pct"] > 0 else ""
        print(
            f"{a['commodity'].title():<14} {a['mandi'].title():<14} {a['state'].title():<14} "
            f"₹{a['avg_price_yesterday']:>7.0f}  ₹{a['avg_price_today']:>7.0f} "
            f"{sign}{a['price_change_pct_display']:>6.1f}%"
        )


# ─────────────────────────────────────────────────────────────────────────────
# CLI entry-point
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    check_and_alert()
