FROM apache/airflow:2.9.0-python3.9

# ── System dependencies + JAR cache dir (single root layer) ──────────────────
USER root

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        openjdk-17-jre-headless \
        procps \
        curl \
    && apt-get autoremove -yqq --purge \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /opt/spark/ivy \
    && chown -R 50000:0 /opt/spark/ivy

# Set Java home (amd64; ARM users: change to java-17-openjdk-arm64)
ENV JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
ENV PATH="${JAVA_HOME}/bin:${PATH}"

# Spark environment — critical for correct behaviour inside Docker
ENV SPARK_LOCAL_IP=127.0.0.1
ENV PYSPARK_PYTHON=python3
ENV PYSPARK_DRIVER_PYTHON=python3
ENV IVY_HOME=/opt/spark/ivy

# ── Python deps + Delta Lake JAR pre-cache (single airflow layer) ─────────────
USER airflow

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir \
        pyspark==3.5.0 \
        delta-spark==3.0.0 \
        pandas==2.2.0 \
        requests==2.31.0 \
        slack-sdk==3.27.0 \
        python-dotenv==1.0.0 \
        streamlit==1.31.0 \
        plotly==5.18.0 \
        deltalake==0.15.0 \
        pyarrow==15.0.0 \
    && JAVA_TOOL_OPTIONS="-Xmx512m -XX:+UseSerialGC" \
       python3 -c "\
from pyspark.sql import SparkSession; \
from delta import configure_spark_with_delta_pip; \
spark = configure_spark_with_delta_pip( \
    SparkSession.builder \
    .master('local[1]') \
    .appName('jar-warmup') \
    .config('spark.ui.enabled', 'false') \
    .config('spark.driver.host', '127.0.0.1') \
    .config('spark.driver.bindAddress', '127.0.0.1') \
    .config('spark.driver.extraJavaOptions', '-Divy.home=/opt/spark/ivy') \
).getOrCreate(); \
spark.stop(); \
print('Delta Lake JARs pre-cached.')" \
    && echo "JAR warmup complete." \
    || echo "JAR warmup skipped (no internet at build time) — will download on first run."
