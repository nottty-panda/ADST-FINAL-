import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_PATH = os.getenv("DATABASE_PATH", "./data/metrics.db")
COLLECTION_INTERVAL = int(os.getenv("COLLECTION_INTERVAL_SECONDS", "60"))
RETENTION_DAYS = int(os.getenv("METRICS_RETENTION_DAYS", "30"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "DEBUG")
API_HOST = os.getenv("API_HOST", "localhost")
API_PORT = int(os.getenv("API_PORT", "8000"))

# where the collector gets its readings: "system" (real host + DB probe) or "synthetic" (fake demo data)
DATA_SOURCE = os.getenv("DATA_SOURCE", "system").lower()
# start the collector together with the API (set to false to run the API read-only)
COLLECTOR_ENABLED = os.getenv("COLLECTOR_ENABLED", "true").lower() in ("1", "true", "yes")
# disk throughput that counts as 100% busy, used to turn MB/s into disk_io_percent
DISK_IO_MAX_MBPS = float(os.getenv("DISK_IO_MAX_MBPS", "200"))
