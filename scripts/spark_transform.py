"""
Silver & Gold Layer Transformation — PySpark + Delta Lake

Medallion Architecture:
  Bronze (raw JSON)
    → Silver (cleaned, deduplicated, typed Delta table)
      → Gold  (aggregated analytics Delta table)

Run standalone:
    python scripts/spark_transform.py
"""

import os
import sys
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("spark_transform")

DATA_DIR   = Path(os.getenv("DATA_DIR", "./data"))
BRONZE_DIR = DATA_DIR / "bronze"
SILVER_DIR = DATA_DIR / "silver"
GOLD_DIR   = DATA_DIR / "gold"


# ─────────────────────────────────────────────────────────────────────────────
# Spark Session
# ─────────────────────────────────────────────────────────────────────────────
def get_spark_session():
    """
    Build a Spark session with Delta Lake extensions.
    `configure_spark_with_delta_pip` handles JAR resolution automatically
    when delta-spark is installed via pip.
    """
    try:
        from pyspark.sql import SparkSession
        from delta import configure_spark_with_delta_pip

        ivy_home = os.getenv("IVY_HOME", "/opt/spark/ivy")

        builder = (
            SparkSession.builder
            .appName("MandiPricePipeline")
            .master("local[*]")
            .config("spark.sql.extensions",
                    "io.delta.sql.DeltaSparkSessionExtension")
            .config("spark.sql.catalog.spark_catalog",
                    "org.apache.spark.sql.delta.catalog.DeltaCatalog")
            .config("spark.sql.warehouse.dir",
                    str(DATA_DIR / "warehouse"))
            .config("spark.driver.memory", "2g")
            # Reduce shuffle partitions for local/dev workloads
            .config("spark.sql.shuffle.partitions", "4")
            # Docker: bind to loopback so Spark doesn't try to resolve the
            # container hostname (which is unroutable from within the container)
            .config("spark.driver.host", "127.0.0.1")
            .config("spark.driver.bindAddress", "127.0.0.1")
            # Disable Spark UI to avoid port-conflict noise inside Docker
            .config("spark.ui.enabled", "false")
            # Point Ivy to the pre-cached JAR directory (see Dockerfile + volume)
            .config("spark.driver.extraJavaOptions",
                    f"-Divy.home={ivy_home}")
        )

        spark = configure_spark_with_delta_pip(builder).getOrCreate()
        spark.sparkContext.setLogLevel("WARN")
        logger.info("Spark session started (local[*] + Delta Lake).")
        return spark

    except Exception as exc:
        logger.error(f"Spark initialisation failed: {exc}")
        raise


# ─────────────────────────────────────────────────────────────────────────────
# Bronze → in-memory DataFrame
# ─────────────────────────────────────────────────────────────────────────────
def load_bronze(spark, lookback_days: int = 30):
    """
    Read the last `lookback_days` Bronze JSON files into a single Spark DataFrame.
    Returns None if no Bronze files are found.
    """
    today = datetime.utcnow()
    all_records: list[dict] = []

    for offset in range(lookback_days):
        target   = today - timedelta(days=offset)
        date_str = target.strftime("%Y-%m-%d")
        path     = BRONZE_DIR / f"mandi_data_{date_str}.json"

        if not path.exists():
            continue

        try:
            with open(path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
            for rec in payload.get("records", []):
                rec["ingestion_date"] = date_str
                all_records.append(rec)
        except (json.JSONDecodeError, KeyError) as exc:
            logger.warning(f"Skipping malformed file {path}: {exc}")

    if not all_records:
        logger.error(
            "No Bronze files found for the last %d days. "
            "Run  python scripts/ingest_data.py --backfill  first.",
            lookback_days,
        )
        return None

    df = spark.createDataFrame(all_records)
    logger.info(f"Loaded {df.count():,} raw records from Bronze layer.")
    return df


# ─────────────────────────────────────────────────────────────────────────────
# Bronze → Silver
# ─────────────────────────────────────────────────────────────────────────────
def bronze_to_silver(spark, bronze_df):
    """
    Cleaning rules applied in Silver:
      • Lowercase + trim all string columns
      • Cast price / quantity to Double
      • Drop rows where price ≤ 0 or quantity ≤ 0
      • Deduplicate on (commodity, mandi, date)
      • Add derived column price_per_quintal
    """
    from pyspark.sql import functions as F
    from pyspark.sql.types import DoubleType

    logger.info("Bronze → Silver transformation …")

    silver_df = (
        bronze_df
        .select(
            F.trim(F.lower(F.col("commodity"))).alias("commodity"),
            F.trim(F.lower(F.col("mandi"))).alias("mandi"),
            F.trim(F.lower(F.col("state"))).alias("state"),
            F.col("price").cast(DoubleType()),
            F.col("min_price").cast(DoubleType()),
            F.col("max_price").cast(DoubleType()),
            F.col("quantity").cast(DoubleType()),
            F.col("arrival").cast(DoubleType()),
            F.col("unit"),
            F.to_date(F.col("date"), "yyyy-MM-dd").alias("date"),
            F.col("ingestion_date"),
        )
        # Data quality filters
        .filter(F.col("price") > 0)
        .filter(F.col("quantity") > 0)
        .filter(F.col("commodity").isNotNull())
        .filter(F.col("mandi").isNotNull())
        # Deduplicate: keep one row per commodity × mandi × day
        .dropDuplicates(["commodity", "mandi", "date"])
        # Derived metric: modal price normalised to per-quintal basis
        .withColumn(
            "price_per_quintal",
            F.round(F.col("price") / F.col("quantity") * 100, 2),
        )
    )

    silver_count = silver_df.count()
    silver_path  = str(SILVER_DIR / "mandi_silver")

    (
        silver_df.write
        .format("delta")
        .mode("overwrite")
        .option("overwriteSchema", "true")
        .partitionBy("state")
        .save(silver_path)
    )

    logger.info(f"Silver layer: {silver_count:,} records written → {silver_path}")
    return silver_df, silver_count


# ─────────────────────────────────────────────────────────────────────────────
# Silver → Gold
# ─────────────────────────────────────────────────────────────────────────────
def silver_to_gold(spark, silver_df):
    """
    Gold aggregations (one row per mandi × commodity × day):
      • avg_price, max_price, min_price, price_stddev
      • total_quantity, trade_count
      • price_volatility = stddev / avg  (coefficient of variation)
    """
    from pyspark.sql import functions as F

    logger.info("Silver → Gold aggregation …")

    gold_df = (
        silver_df
        .groupBy(
            "mandi",
            "state",
            "commodity",
            F.date_trunc("day", F.col("date").cast("timestamp")).alias("price_date"),
        )
        .agg(
            F.round(F.avg("price"),    2).alias("avg_price"),
            F.round(F.max("price"),    2).alias("max_price"),
            F.round(F.min("price"),    2).alias("min_price"),
            F.round(F.stddev("price"), 2).alias("price_stddev"),
            F.round(F.sum("quantity"), 2).alias("total_quantity"),
            F.count("*").alias("trade_count"),
        )
        # Coefficient of variation — measures relative price volatility
        .withColumn(
            "price_volatility",
            F.round(F.col("price_stddev") / F.col("avg_price"), 4),
        )
        # Replace null stddev (single-row groups) with 0
        .fillna({"price_stddev": 0.0, "price_volatility": 0.0})
    )

    gold_count = gold_df.count()
    gold_path  = str(GOLD_DIR / "mandi_gold")

    (
        gold_df.write
        .format("delta")
        .mode("overwrite")
        .option("overwriteSchema", "true")
        .partitionBy("state")
        .save(gold_path)
    )

    logger.info(f"Gold layer: {gold_count:,} records written → {gold_path}")
    return gold_df, gold_count


# ─────────────────────────────────────────────────────────────────────────────
# Orchestrator
# ─────────────────────────────────────────────────────────────────────────────
def transform(lookback_days: int = 30) -> None:
    """
    Full Bronze → Silver → Gold pipeline.
    Called by the Airflow PythonOperator and directly from CLI.
    """
    spark = None
    try:
        spark = get_spark_session()

        bronze_df = load_bronze(spark, lookback_days=lookback_days)
        if bronze_df is None:
            sys.exit(1)

        bronze_count          = bronze_df.count()
        silver_df, silver_cnt = bronze_to_silver(spark, bronze_df)
        _,         gold_cnt   = silver_to_gold(spark, silver_df)

        print(
            f"Transformed {bronze_count:,} records: "
            f"Bronze → Silver({silver_cnt:,}) → Gold({gold_cnt:,})"
        )
        logger.info("Transformation pipeline complete ✓")

    except Exception as exc:
        logger.error(f"Pipeline failed: {exc}")
        raise

    finally:
        if spark:
            spark.stop()
            logger.info("Spark session stopped.")


# ─────────────────────────────────────────────────────────────────────────────
# CLI entry-point
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    transform()
