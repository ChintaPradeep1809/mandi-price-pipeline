# Indian Agricultural Price Intelligence Pipeline

> **End-to-end data engineering portfolio project** — Apache Airflow · PySpark · Delta Lake · Streamlit

![Python](https://img.shields.io/badge/Python-3.9+-blue)
![Airflow](https://img.shields.io/badge/Apache%20Airflow-2.9.0-017CEE)
![PySpark](https://img.shields.io/badge/PySpark-3.5.0-E25A1C)
![Delta Lake](https://img.shields.io/badge/Delta%20Lake-3.0-00ADD8)
![Streamlit](https://img.shields.io/badge/Streamlit-1.31-FF4B4B)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED)

---

## Overview

A production-grade data engineering pipeline that ingests, transforms, and analyses daily agricultural commodity price data from Indian mandis (wholesale markets). Built to demonstrate real-world skills in pipeline orchestration, distributed processing, lakehouse architecture, and operational alerting.

![Dashboard Header](assets/dashboard_header.png)

![Price Scorecard](assets/dashboard_scorecard.png)

![Price Trends](assets/dashboard_trends.png)

---

## Problem Statement

Indian agricultural price data is fragmented across thousands of mandis. Farmers, traders, and policy-makers have no unified view of:
- Price volatility by commodity and region
- Day-over-day price anomalies that signal supply disruptions
- Historical trends for seasonal planning

This pipeline aggregates, cleans, and surfaces that intelligence automatically every 6 hours.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Data Source           Orchestration           Processing              │
│  ─────────────         ─────────────           ──────────              │
│  Data.gov.in API  →   Apache Airflow 2.9  →   PySpark 3.5 (local)    │
│  (or mock data)        DAG: every 6 hrs        + Delta Lake 3.0        │
│                                                                         │
│  ┌─────────┐     ┌──────────┐     ┌──────────┐     ┌────────────────┐ │
│  │ Bronze  │ →   │  Silver  │ →   │   Gold   │ →   │   Dashboard    │ │
│  │ Raw JSON│     │  Delta   │     │  Delta   │     │   Streamlit    │ │
│  └─────────┘     └──────────┘     └──────────┘     └────────────────┘ │
│                                         │                               │
│                                         └──→  Slack Alerts              │
└─────────────────────────────────────────────────────────────────────────┘
```

See [architecture.md](architecture.md) for the full Mermaid diagram.

---

## Tech Stack

| Layer | Technology | Version |
|-------|-----------|---------|
| Orchestration | Apache Airflow | 2.9.0 |
| Processing | Apache Spark (PySpark) | 3.5.0 |
| Storage format | Delta Lake | 3.0.0 |
| Dashboard | Streamlit + Plotly | 1.31.0 |
| Alerting | Slack Webhooks | slack-sdk 3.27 |
| Infrastructure | Docker Compose | — |
| Language | Python | 3.9+ |
| Database | PostgreSQL | 15 |

---

## Data Flow

```
1.  INGEST (Bronze)
    ├── Try Data.gov.in Agmarknet API  (requires DATA_GOV_API_KEY)
    └── Fallback: deterministic mock data (realistic prices, 10 mandis × 10 states)
        └── Saves: data/bronze/mandi_data_YYYY-MM-DD.json

2.  TRANSFORM (Silver)
    ├── dropDuplicates(['commodity', 'mandi', 'date'])
    ├── filter(price > 0 AND quantity > 0)
    ├── Lowercase + trim all strings
    ├── Cast to correct types (Double, Date)
    ├── withColumn('price_per_quintal', price / quantity × 100)
    └── Writes Delta table: data/silver/mandi_silver  (partitioned by state)

3.  AGGREGATE (Gold)
    ├── groupBy(mandi, state, commodity, date_trunc('day'))
    ├── agg: avg_price, max_price, min_price, stddev, total_quantity, trade_count
    ├── withColumn('price_volatility', stddev / avg_price)
    └── Writes Delta table: data/gold/mandi_gold  (partitioned by state)

4.  ALERT
    ├── Compare today vs yesterday avg_price per commodity × mandi
    ├── Flag if |change| > 20%
    ├── Send Slack webhook (Block Kit formatted)
    └── Write audit log: data/alerts/anomalies_YYYY-MM-DD.json

5.  DASHBOARD
    ├── Chart 1: Price trend lines — top commodities × date range
    ├── Chart 2: Mandi comparison bars — selected commodity
    └── Chart 3: Anomaly table — price changes > 20%
```

---

## How to Run

### Prerequisites
- Docker Desktop installed and running
- (Optional) Slack webhook URL for alerts
- (Optional) Data.gov.in API key for live data

### 1 — Clone and configure

```bash
git clone https://github.com/YOUR_USERNAME/mandi_price_pipeline.git
cd mandi_price_pipeline

cp .env.example .env
# Edit .env and set SLACK_WEBHOOK_URL (optional) and DATA_GOV_API_KEY (optional)
```

### 2 — Start the stack

```bash
docker-compose up --build
```

Wait ~2 minutes for images to build and Airflow to initialise.

| Service | URL | Credentials |
|---------|-----|-------------|
| Airflow UI | http://localhost:8080 | admin / admin |
| Spark Master UI | http://localhost:8081 | — |

### 3 — Seed historical data (first run only)

```bash
# Run inside the airflow-scheduler container
docker-compose exec airflow-scheduler python /opt/airflow/scripts/ingest_data.py --backfill
docker-compose exec airflow-scheduler python /opt/airflow/scripts/spark_transform.py
```

Or locally (requires Python 3.9+ with requirements installed):

```bash
pip install -r requirements.txt

python scripts/ingest_data.py --backfill
python scripts/spark_transform.py
```

### 4 — Enable the DAG

Open http://localhost:8080, toggle **mandi_price_pipeline** ON, then trigger a manual run to verify.

### 5 — Launch the dashboard

```bash
# Locally (reads from ./data/gold/mandi_gold)
streamlit run streamlit/app.py

# Or inside Docker
docker-compose exec airflow-scheduler streamlit run /opt/airflow/streamlit/app.py --server.port 8501
```

Dashboard → http://localhost:8501

### 6 — Stop everything

```bash
docker-compose down
```

---

## Key Features

| Feature | Detail |
|---------|--------|
| **Medallion Architecture** | Bronze (raw) → Silver (clean) → Gold (aggregated) Delta tables |
| **ACID Transactions** | Delta Lake ensures consistent reads/writes even during concurrent pipeline runs |
| **Data Quality** | Deduplication, null/zero filtering, type casting applied at Silver layer |
| **Price Anomaly Detection** | Automatic day-over-day comparison; configurable threshold (default 20%) |
| **Slack Alerts** | Block Kit formatted messages with emoji directional indicators |
| **Realistic Mock Data** | Seasonal price variation + daily random walk for 10 commodities × 10 states |
| **Auto-refresh Dashboard** | 60-second cache TTL + optional live rerun |
| **Fault Tolerant** | Airflow retries = 2, retry delay = 5 min; graceful fallback from API to mock |

---

## Project Structure

```
mandi_price_pipeline/
├── Dockerfile                  # Custom Airflow image with Java + PySpark
├── docker-compose.yml          # Full stack: Airflow + Spark + PostgreSQL
├── requirements.txt            # All Python dependencies
├── .env.example                # Environment variable template
├── architecture.md             # Mermaid architecture diagram source
│
├── dags/
│   └── mandi_price_dag.py      # Airflow DAG (3 tasks, 6-hour schedule)
│
├── scripts/
│   ├── __init__.py
│   ├── ingest_data.py          # Bronze: API fetch + mock generator
│   ├── spark_transform.py      # Silver + Gold: PySpark transformations
│   └── send_alert.py           # Anomaly detection + Slack alerts
│
├── streamlit/
│   └── app.py                  # Dashboard (3 charts, sidebar filters)
│
└── data/
    ├── bronze/                 # Raw JSON files (tracked in git for demo)
    ├── silver/                 # Delta table (gitignored — regenerated by pipeline)
    ├── gold/                   # Delta table (gitignored — regenerated by pipeline)
    └── alerts/                 # Anomaly JSON logs
```

---

## Results / Performance

| Metric | Value |
|--------|-------|
| Records ingested per run | ~200 (mock) / up to 500 (API) |
| Bronze → Silver → Gold latency | < 90 seconds (local Spark) |
| Anomaly detection latency | < 5 seconds (deltalake reader) |
| Dashboard load time | < 3 seconds (cached) |
| Data freshness | Every 6 hours |

---

## Customisation

**Change anomaly threshold** — edit `ANOMALY_THRESHOLD` in [scripts/send_alert.py](scripts/send_alert.py)

**Add new commodities** — extend `COMMODITIES` and `BASE_PRICES` in [scripts/ingest_data.py](scripts/ingest_data.py)

**Switch to CeleryExecutor** — change `AIRFLOW__CORE__EXECUTOR` in [docker-compose.yml](docker-compose.yml) and add Redis service

**Use live API data** — set `DATA_GOV_API_KEY` in `.env`

---

## Links

- [Data.gov.in Agmarknet Dataset](https://data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070)
- [Apache Airflow Docs](https://airflow.apache.org/docs/)
- [Delta Lake Python Docs](https://docs.delta.io/latest/index.html)
- [PySpark 3.5 Docs](https://spark.apache.org/docs/3.5.0/api/python/)

---

#DataEngineering #ApacheSpark #ApacheAirflow #PySpark #DeltaLake #Streamlit #Python #DataPipeline #MedallionArchitecture #Portfolio
