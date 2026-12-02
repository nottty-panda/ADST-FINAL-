import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import math
import time
from datetime import datetime, timedelta
from src.database import MetricsDB
from src.config import DATABASE_PATH

RUNS = 200
TARGET_MS = 100


def percentile(values, pct):
    """Nearest-rank percentile (pct in 0-100)."""
    ordered = sorted(values)
    return ordered[max(math.ceil(pct / 100 * len(ordered)), 1) - 1]


def profile_queries(runs=RUNS):
    """Measure query performance on the real database (run it on seeded or collected data)."""
    db = MetricsDB(DATABASE_PATH)
    rows = db.conn.execute("SELECT COUNT(*) FROM metrics").fetchone()[0]

    print("\n=== QUERY PERFORMANCE PROFILING ===")
    print(f"database: {DATABASE_PATH}, {rows} rows, {runs} runs per query\n")
    if rows == 0:
        print("The database is empty, nothing to measure. Seed it first: python -m scripts.seed_history")
        db.close()
        return

    now = datetime.now()
    end = now.isoformat()
    latest_ts = db.get_latest("latency_p95")[0]  # an exact timestamp that really exists
    queries = [
        ("get_metrics (7 days)", lambda: db.get_metrics("latency_p95", (now - timedelta(days=7)).isoformat(), end)),
        ("get_metrics (1 day)", lambda: db.get_metrics("latency_p95", (now - timedelta(days=1)).isoformat(), end)),
        ("get_latest", lambda: db.get_latest("latency_p95")),
        ("get_all_at_time", lambda: db.get_all_at_time(latest_ts)),
    ]

    print("--- paste into docs/PERFORMANCE.md ---")
    for name, query_func in queries:
        times = []
        returned = 0
        for _ in range(runs):
            t0 = time.perf_counter()  # perf_counter: time.time() is too coarse on Windows for sub-ms queries
            result = query_func()
            times.append((time.perf_counter() - t0) * 1000)
            if isinstance(result, tuple):  # get_latest returns one (timestamp, value) pair
                returned = 0 if result[0] is None else 1
            else:
                returned = len(result)

        avg, p95, worst = sum(times) / len(times), percentile(times, 95), max(times)
        verdict = "OK" if p95 < TARGET_MS else "SLOW (target <100ms)"
        print(f"- `{name}`: avg {avg:.2f}ms, p95 {p95:.2f}ms, max {worst:.2f}ms, {returned} rows returned [{verdict}]")
        if returned == 0:
            print("  (0 rows returned: the data is older than this query's window, so the timing means nothing."
                  " Reseed first: python -m scripts.seed_history --reset --inject)")

    db.close()


if __name__ == "__main__":
    profile_queries()