import math
import random
import time
from datetime import datetime
from apscheduler.schedulers.background import BackgroundScheduler
from src.database import MetricsDB
from src.config import COLLECTION_INTERVAL, LOG_LEVEL, DATA_SOURCE, DISK_IO_MAX_MBPS
from src.retention import run_retention
import logging

try:
    import psutil
except ImportError:  # collector falls back to synthetic data
    psutil = None


logging.basicConfig(level=getattr(logging, LOG_LEVEL.upper(), logging.INFO))
logger = logging.getLogger(__name__)

SOURCES = ("system", "synthetic")
PROBE_QUERIES = 50  # small SELECTs timed on every collection to measure DB latency / throughput


class MetricsCollector:
    def __init__(self, db_path, db=None, source=None):
        source = (source or DATA_SOURCE).lower()
        if source not in SOURCES:
            raise ValueError(f"unknown data source {source!r}, expected one of {SOURCES}")
        if source == "system" and psutil is None:
            logger.warning("psutil is not installed, falling back to synthetic data")
            source = "synthetic"
        self.source = source

        # reuse the API's MetricsDB when given one, otherwise open (and own) our own
        self._owns_db = db is None
        self.db = db if db is not None else MetricsDB(db_path)
        self.scheduler = BackgroundScheduler()
        self.collection_count = 0
        self._last_disk = None

        if self.source == "system":
            # first calls only set the reference point, so real readings start at the next call
            psutil.cpu_percent(interval=None)
            self._disk_io_percent()
    
    def get_synthetic_data(self):
        # fake realistic data
        # baseline is like: 1000 queries/sec, 100ms latency, 50% cpu
        # we add random variation so its not too perfect
        now = datetime.now().isoformat()
        
        data = {
            "queries_per_sec": random.uniform(800, 1200),
            "latency_p50": random.uniform(40, 80),
            "latency_p95": random.uniform(80, 150),
            "cpu_percent": random.uniform(30, 70),
            "memory_percent": random.uniform(50, 80),
            "disk_io_percent": random.uniform(10, 40)
        }
        
        return now, data
    
    def _probe_db(self):
        # time a burst of tiny queries against the metrics DB.
        # gives us real latency (p50/p95, in ms) and a throughput figure (queries/sec).
        timings = []
        start = time.perf_counter()
        for _ in range(PROBE_QUERIES):
            t0 = time.perf_counter()
            self.db.get_latest("cpu_percent")
            timings.append((time.perf_counter() - t0) * 1000)
        elapsed = time.perf_counter() - start
        timings.sort()
        p50 = timings[math.ceil(0.50 * len(timings)) - 1]
        p95 = timings[math.ceil(0.95 * len(timings)) - 1]
        qps = len(timings) / elapsed if elapsed > 0 else 0.0
        return qps, p50, p95

    def _disk_io_percent(self):
        # disk throughput since the last call, as a % of DISK_IO_MAX_MBPS
        counters = psutil.disk_io_counters()
        if counters is None:
            return 0.0
        now = time.monotonic()
        total = counters.read_bytes + counters.write_bytes
        last = self._last_disk
        self._last_disk = (now, total)
        if last is None or now <= last[0]:
            return 0.0
        mb_per_sec = (total - last[1]) / (now - last[0]) / 1_000_000
        return min(100.0, max(0.0, mb_per_sec / DISK_IO_MAX_MBPS * 100))

    def get_system_data(self):
        # real readings: cpu/memory/disk from the host, latency/throughput from a DB probe
        now = datetime.now().isoformat()
        qps, p50, p95 = self._probe_db()
        data = {
            "queries_per_sec": qps,
            "latency_p50": p50,
            "latency_p95": p95,
            "cpu_percent": psutil.cpu_percent(interval=None),  # average since last collection
            "memory_percent": psutil.virtual_memory().percent,
            "disk_io_percent": self._disk_io_percent(),
        }
        return now, data

    def get_data(self):
        if self.source == "system":
            return self.get_system_data()
        return self.get_synthetic_data()

    def collect(self):
        # called every 60 seconds
        # grab all metrics, validate, save to db
        try:
            now, metrics = self.get_data()
            
            for name, val in metrics.items():
                try:
                    row_id = self.db.insert(now, name, val)
                    if row_id:
                        logger.debug(f"✓ {name}: {val:.2f}")
                    else:
                        logger.error(f"✗ {name} failed")
                except ValueError as e:
                    logger.error(f"✗ {name} validation: {e}")
        
        except Exception as e:
            logger.error(f"✗ collection failed: {e}")

        # Every 100 collections (100 * 60s = ~1.67 hours), run cleanup.
        if self.collection_count % 100 == 0:
            deleted = run_retention(self.db)
            logger.info(f"cleanup: {deleted} rows deleted")

        self.collection_count += 1

    def start(self):
        # run collector every 60 seconds in background
        self.scheduler.add_job(
            self.collect,
            'interval',
            seconds=COLLECTION_INTERVAL,
            id='collector',
            replace_existing=True
        )
        self.scheduler.start()
        logger.info("✓ collector started (source=%s, every %ss)", self.source, COLLECTION_INTERVAL)
    
    def stop(self):
        if self.scheduler.running:
            self.scheduler.shutdown()
        if self._owns_db:  # a DB handed in by the API is closed by the API
            self.db.close()
        logger.info("✓ collector stopped")

# test it standalone
if __name__ == "__main__":
    from src.config import DATABASE_PATH
    
    collector = MetricsCollector(DATABASE_PATH)
    collector.start()
    
    import time
    time.sleep(120)  # let it run 2 min, should have ~2 collections
    
    collector.stop()