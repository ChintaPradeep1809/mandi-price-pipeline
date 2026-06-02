"""
Bronze Layer — Data Ingestion
Fetches agricultural commodity price data from Data.gov.in API.
Falls back to realistic mock data when API key is absent or unavailable.

Standalone usage:
    python scripts/ingest_data.py              # today only
    python scripts/ingest_data.py --backfill   # last 30 days (for demo setup)
"""

from __future__ import annotations

import os
import sys
import json
import random
import logging
import argparse
import requests
from datetime import datetime, timedelta
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("ingest")

# ─────────────────────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────────────────────
DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))
BRONZE_DIR = DATA_DIR / "bronze"

API_KEY = os.getenv("DATA_GOV_API_KEY", "")
API_URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"
API_TIMEOUT = 15  # seconds

# ─────────────────────────────────────────────────────────────────────────────
# Reference data for mock generation
# ─────────────────────────────────────────────────────────────────────────────
COMMODITIES = [
    "Tomato", "Onion", "Rice", "Wheat", "Cotton",
    "Potato", "Maize", "Soybean", "Sugarcane", "Mustard",
]

MANDIS: dict[str, list[str]] = {
    "Maharashtra":     ["Pune", "Nashik", "Nagpur", "Aurangabad"],
    "Uttar Pradesh":   ["Lucknow", "Kanpur", "Agra", "Varanasi"],
    "Punjab":          ["Amritsar", "Ludhiana", "Jalandhar", "Patiala"],
    "Karnataka":       ["Bangalore", "Mysore", "Hubli", "Belgaum"],
    "Madhya Pradesh":  ["Indore", "Bhopal", "Gwalior", "Jabalpur"],
    "Rajasthan":       ["Jaipur", "Jodhpur", "Kota", "Ajmer"],
    "Gujarat":         ["Ahmedabad", "Surat", "Vadodara", "Rajkot"],
    "Andhra Pradesh":  ["Hyderabad", "Vijayawada", "Visakhapatnam", "Guntur"],
    "Tamil Nadu":      ["Chennai", "Coimbatore", "Madurai", "Salem"],
    "West Bengal":     ["Kolkata", "Siliguri", "Asansol", "Durgapur"],
}

# Modal prices in INR per quintal (100 kg)
BASE_PRICES: dict[str, float] = {
    "Tomato":    2500.0,
    "Onion":     1800.0,
    "Rice":      3200.0,
    "Wheat":     2100.0,
    "Cotton":    6500.0,
    "Potato":    1200.0,
    "Maize":     1900.0,
    "Soybean":   4100.0,
    "Sugarcane":  350.0,
    "Mustard":   5200.0,
}

# Seasonal multiplier by month (harvest months drive prices down)
SEASON_FACTORS: dict[int, float] = {
    1: 1.10, 2: 1.08, 3: 0.98, 4: 0.95,
    5: 0.92, 6: 0.94, 7: 0.97, 8: 1.00,
    9: 1.02, 10: 1.05, 11: 1.12, 12: 1.15,
}


# ─────────────────────────────────────────────────────────────────────────────
# API Fetch
# ─────────────────────────────────────────────────────────────────────────────
def fetch_from_api(date_str: str) -> list[dict]:
    """Attempt live fetch from Data.gov.in Agmarknet resource."""
    if not API_KEY:
        logger.info("DATA_GOV_API_KEY not set — skipping live API call.")
        return []

    params = {
        "api-key": API_KEY,
        "format": "json",
        "limit": 500,
        "filters[Arrival_Date]": date_str,
    }

    try:
        resp = requests.get(API_URL, params=params, timeout=API_TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()

        records = []
        for item in payload.get("records", []):
            try:
                records.append({
                    "commodity":  item.get("Commodity", "Unknown"),
                    "mandi":      item.get("Market", "Unknown"),
                    "state":      item.get("State", "Unknown"),
                    "price":      float(item.get("Modal_Price", 0) or 0),
                    "min_price":  float(item.get("Min_Price", 0) or 0),
                    "max_price":  float(item.get("Max_Price", 0) or 0),
                    "quantity":   float(item.get("Arrivals_in_Qtl", 1) or 1),
                    "date":       item.get("Arrival_Date", date_str),
                    "arrival":    float(item.get("Arrivals_in_Qtl", 1) or 1),
                    "unit":       "Quintal",
                })
            except (ValueError, TypeError):
                continue  # skip malformed rows

        logger.info(f"API returned {len(records)} records for {date_str}.")
        return records

    except requests.exceptions.RequestException as exc:
        logger.warning(f"API request failed ({exc}) — using mock data.")
        return []


# ─────────────────────────────────────────────────────────────────────────────
# Mock Data Generator
# ─────────────────────────────────────────────────────────────────────────────
def generate_mock_data(date_str: str, num_records: int = 200) -> list[dict]:
    """
    Generate realistic Indian agricultural price data.
    Incorporates seasonal variation and day-to-day random walk to make
    charts and anomaly detection look authentic.
    """
    rng = random.Random(date_str)          # deterministic seed per date
    date_obj = datetime.strptime(date_str, "%Y-%m-%d")
    season = SEASON_FACTORS.get(date_obj.month, 1.0)

    records: list[dict] = []
    for _ in range(num_records):
        commodity = rng.choice(COMMODITIES)
        state     = rng.choice(list(MANDIS.keys()))
        mandi     = rng.choice(MANDIS[state])

        base = BASE_PRICES[commodity]

        # Daily price = base × seasonal × random walk (±12%)
        daily_factor = rng.uniform(0.88, 1.12)
        modal = round(base * season * daily_factor, 2)
        min_p = round(modal * rng.uniform(0.88, 0.97), 2)
        max_p = round(modal * rng.uniform(1.03, 1.14), 2)
        qty   = round(rng.uniform(50, 2000), 2)

        records.append({
            "commodity": commodity,
            "mandi":     mandi,
            "state":     state,
            "price":     modal,
            "min_price": min_p,
            "max_price": max_p,
            "quantity":  qty,
            "date":      date_str,
            "arrival":   qty,
            "unit":      "Quintal",
        })

    return records


# ─────────────────────────────────────────────────────────────────────────────
# Bronze Writer
# ─────────────────────────────────────────────────────────────────────────────
def save_to_bronze(records: list[dict], date_str: str) -> Path:
    """Persist records as JSON in the Bronze layer with full provenance metadata."""
    BRONZE_DIR.mkdir(parents=True, exist_ok=True)
    out_path = BRONZE_DIR / f"mandi_data_{date_str}.json"

    payload = {
        "metadata": {
            "ingestion_timestamp": datetime.utcnow().isoformat() + "Z",
            "source":              "data.gov.in/agmarknet" if API_KEY else "mock_generator_v1",
            "record_count":        len(records),
            "date":                date_str,
            "pipeline_version":    "1.0.0",
            "schema_version":      "2024.01",
        },
        "records": records,
    }

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)

    return out_path


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def ingest(target_date: datetime | None = None) -> int:
    """
    Ingest price data for a single date.
    Called directly by the Airflow PythonOperator.

    Returns the number of records written to Bronze.
    """
    if target_date is None:
        target_date = datetime.utcnow()

    date_str = target_date.strftime("%Y-%m-%d")
    logger.info(f"Ingesting data for {date_str} …")

    records = fetch_from_api(date_str) or generate_mock_data(date_str)
    out_path = save_to_bronze(records, date_str)

    count = len(records)
    source = "API" if API_KEY else "mock generator"
    print(f"Ingested {count} records from {source} → {out_path}")
    return count


# ─────────────────────────────────────────────────────────────────────────────
# CLI entry-point
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Mandi Price Ingestion")
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="Generate/fetch the last 30 days of data (use once for demo setup)",
    )
    args = parser.parse_args()

    today = datetime.utcnow()

    if args.backfill:
        print("Running 30-day historical backfill …")
        for days_ago in range(29, -1, -1):   # 29 days back → today
            target = today - timedelta(days=days_ago)
            ingest(target)
        print("Backfill complete. Dashboard is ready to run.")
    else:
        ingest(today)
