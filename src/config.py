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

# seconds the API keeps expensive read results (anomaly scan, range queries) in memory. 0 turns the cache off.
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "30"))

# print one log line per HTTP request. turn off (false) for load tests: printing to a console is slow.
ACCESS_LOG = os.getenv("ACCESS_LOG", "true").lower() in ("1", "true", "yes")

# --- email alerts (leave SMTP_HOST empty to print mock alerts instead) ---
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
ALERT_FROM = os.getenv("ALERT_FROM", "")
ALERT_TO = os.getenv("ALERT_TO", "")  # comma separated list
# working hours used to split baselines (Monday to Friday, start inclusive, end exclusive, 0-24)
BUSINESS_HOURS_START = int(os.getenv("BUSINESS_HOURS_START", "9"))
BUSINESS_HOURS_END = int(os.getenv("BUSINESS_HOURS_END", "18"))
