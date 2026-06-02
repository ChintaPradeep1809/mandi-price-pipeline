# Architecture Diagram — Mermaid Source

Copy the code block below into [Mermaid Live Editor](https://mermaid.live/) to export as PNG.

```mermaid
flowchart TD
    subgraph SOURCE["🌐 Data Source"]
        A1["Data.gov.in API\n(Agmarknet)"]
        A2["Mock Generator\n(fallback)"]
    end

    subgraph ORCHESTRATION["⚙️ Orchestration — Apache Airflow 2.9"]
        direction TB
        O1["DAG: mandi_price_pipeline\n⏱ every 6 hours"]
        T1["Task 1\ningest_mandi_data"]
        T2["Task 2\nspark_transform"]
        T3["Task 3\ncheck_anomaly_alert"]
        O1 --> T1 --> T2 --> T3
    end

    subgraph MEDALLION["🏅 Medallion Architecture — Delta Lake"]
        direction LR
        B["🥉 Bronze Layer\ndata/bronze/\nRaw JSON\nmandi_data_YYYY-MM-DD.json"]
        S["🥈 Silver Layer\ndata/silver/mandi_silver\nDelta Table\nCleaned · Typed · Deduped"]
        G["🥇 Gold Layer\ndata/gold/mandi_gold\nDelta Table\nAggregated · Analytics-ready"]
        B -->|"PySpark\ndropDuplicates\nfilter · cast\nprice_per_quintal"| S
        S -->|"PySpark\ngroupBy mandi·commodity·day\navg/max/min price\nvolatility"| G
    end

    subgraph COMPUTE["⚡ Compute — Apache Spark 3.5"]
        SP1["Spark Master\n:8081"]
        SP2["Spark Worker\n2 cores · 2 GB"]
        SP1 --- SP2
    end

    subgraph OUTPUTS["📊 Outputs"]
        D["Streamlit Dashboard\n:8501\n3 interactive charts\nauto-refresh 60s"]
        SL["Slack Webhook\n🔔 Price Anomaly Alerts\n> 20% change"]
        AL["Alert Audit Log\ndata/alerts/\nJSON"]
    end

    A1 -->|"JSON records"| T1
    A2 -.->|"fallback"| T1
    T1 -->|"write"| B
    T2 -->|"PySpark local[*]"| MEDALLION
    T3 -->|"read Gold"| G
    G --> D
    T3 --> SL
    T3 --> AL

    subgraph INFRA["🐳 Docker Compose"]
        DB["PostgreSQL 15\nAirflow metadata"]
        AW["airflow-webserver :8080"]
        AS["airflow-scheduler"]
    end

    style SOURCE       fill:#e3f2fd,stroke:#1565c0
    style ORCHESTRATION fill:#fff8e1,stroke:#f9a825
    style MEDALLION    fill:#f3e5f5,stroke:#6a1b9a
    style COMPUTE      fill:#e8f5e9,stroke:#2e7d32
    style OUTPUTS      fill:#fce4ec,stroke:#c62828
    style INFRA        fill:#e0f2f1,stroke:#00695c
```

## Data Flow Summary

| Step | From | To | Tool | Output |
|------|------|----|------|--------|
| 1 | API / Mock | Bronze | Python `requests` | `mandi_data_YYYY-MM-DD.json` |
| 2 | Bronze | Silver | PySpark + Delta | Cleaned Delta table (partitioned by state) |
| 3 | Silver | Gold | PySpark + Delta | Aggregated Delta table (partitioned by state) |
| 4 | Gold | Dashboard | Streamlit + deltalake | Live charts |
| 5 | Gold | Slack | `slack-sdk` | Anomaly alert message |
