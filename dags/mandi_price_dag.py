"""
Indian Agricultural Price Intelligence Pipeline — Airflow DAG

Orchestrates: Ingestion (Bronze) → PySpark Transform (Silver/Gold) → Anomaly Alerts
Schedule: every 6 hours
"""

import sys
import os
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator

# Make /opt/airflow importable so scripts.* modules resolve inside Docker
sys.path.insert(0, os.getenv("PYTHONPATH", "/opt/airflow"))

# ─────────────────────────────────────────────────────────────────────────────
# Default arguments
# ─────────────────────────────────────────────────────────────────────────────
default_args = {
    "owner": "data-engineering",
    "depends_on_past": False,
    "email_on_failure": False,
    "email_on_retry": False,
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
}


# ─────────────────────────────────────────────────────────────────────────────
# Task callables
# ─────────────────────────────────────────────────────────────────────────────
def ingest_mandi_data(**context):
    """
    Task 1 — Bronze Layer Ingestion
    Fetches today's mandi price data from Data.gov.in API (or mock) and
    writes a JSON file to data/bronze/mandi_data_YYYY-MM-DD.json.
    """
    from scripts.ingest_data import ingest
    from datetime import datetime

    logical_date = context.get("logical_date") or datetime.utcnow()
    record_count = ingest(target_date=logical_date)
    print(f"[DAG] Ingested {record_count} records for {logical_date.strftime('%Y-%m-%d')}")


def spark_transform(**context):
    """
    Task 2 — Silver & Gold Transformation
    Runs PySpark pipeline: Bronze JSON → Silver Delta (cleaned) → Gold Delta (aggregated).
    """
    from scripts.spark_transform import transform

    transform()
    print("[DAG] Bronze → Silver → Gold transformation complete.")


def check_anomaly_alert(**context):
    """
    Task 3 — Anomaly Detection & Slack Alert
    Compares today's avg_price vs yesterday's in the Gold layer.
    Sends a Slack webhook message if any commodity changes by >20%.
    """
    from scripts.send_alert import check_and_alert

    check_and_alert()
    print("[DAG] Anomaly check complete.")


# ─────────────────────────────────────────────────────────────────────────────
# DAG definition
# ─────────────────────────────────────────────────────────────────────────────
with DAG(
    dag_id="mandi_price_pipeline",
    default_args=default_args,
    description="End-to-end Indian agricultural price intelligence pipeline (Bronze → Silver → Gold → Alerts)",
    schedule_interval="0 */6 * * *",   # every 6 hours
    start_date=datetime(2024, 1, 1),
    catchup=False,
    max_active_runs=1,
    tags=["mandi", "agriculture", "data-pipeline"],
) as dag:

    t1_ingest = PythonOperator(
        task_id="ingest_mandi_data",
        python_callable=ingest_mandi_data,
        doc_md=(
            "**Bronze Layer** — Fetches daily mandi price data from APMS/Data.gov.in API "
            "and saves raw JSON to `data/bronze/`."
        ),
    )

    t2_transform = PythonOperator(
        task_id="spark_transform",
        python_callable=spark_transform,
        doc_md=(
            "**Silver + Gold Layers** — PySpark job:\n"
            "- Bronze → Silver: dedup, filter, standardise, price_per_quintal\n"
            "- Silver → Gold: group by mandi/commodity/day, aggregate stats, volatility"
        ),
    )

    t3_alert = PythonOperator(
        task_id="check_anomaly_alert",
        python_callable=check_anomaly_alert,
        doc_md=(
            "**Anomaly Alerts** — Reads Gold layer, compares consecutive-day prices. "
            "Sends Slack webhook if any commodity/mandi has >20% price change."
        ),
    )

    # Linear dependency chain
    t1_ingest >> t2_transform >> t3_alert
