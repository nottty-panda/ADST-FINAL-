"""Shows, at the database level, what the tool stores and how the indexes are used.

Handy for the project video and for debugging:

    python -m scripts.demo_db
"""
import sqlite3
import time
from datetime import datetime, timedelta

from src.config import DATABASE_PATH


def timed(conn, sql, params, runs=20):
    """Average milliseconds per run of a query (all rows are fetched)."""
    start = time.perf_counter()
    for _ in range(runs):
        conn.execute(sql, params).fetchall()
    return (time.perf_counter() - start) / runs * 1000


def main():
    conn = sqlite3.connect(DATABASE_PATH)

    print("=== 1. DBMS and settings ===")
    print(f"DBMS:          SQLite {sqlite3.sqlite_version}")
    print(f"database file: {DATABASE_PATH}")
    print(f"journal mode:  {conn.execute('PRAGMA journal_mode').fetchone()[0]}  (wal = readers do not block the writer)")

    print("\n=== 2. Rows ===")
    total = conn.execute("SELECT COUNT(*) FROM metrics").fetchone()[0]
    print(f"total rows: {total}")
    for name, count, first, last in conn.execute(
            "SELECT metric_name, COUNT(*), MIN(timestamp), MAX(timestamp) FROM metrics GROUP BY metric_name"):
        print(f"  {name:<16}{count:>7} rows   {first[:16]}  ->  {last[:16]}")

    print("\n=== 3. Indexes on the metrics table ===")
    for name, sql in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'metrics' AND sql IS NOT NULL"):
        print(f"  {sql}")

    print("\n=== 4. Query plans: with the index vs a forced full table scan ===")
    now = datetime.now()
    query = "SELECT timestamp, value FROM metrics {hint} WHERE metric_name = ? AND timestamp BETWEEN ? AND ? ORDER BY timestamp ASC"
    windows = (("last 7 days", timedelta(days=7)), ("last 1 hour", timedelta(hours=1)))
    for label, span in windows:
        params = ("latency_p95", (now - span).isoformat(), now.isoformat())
        indexed, full_scan = query.format(hint=""), query.format(hint="NOT INDEXED")

        print(f"\n  range query, {label}:")
        for name, sql in (("with the index  ", indexed), ("forced full scan", full_scan)):
            plan = " | ".join(row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params))
            print(f"    {name}: {plan}")

        rows = len(conn.execute(indexed, params).fetchall())
        fast, slow = timed(conn, indexed, params), timed(conn, full_scan, params)
        print(f"    rows returned: {rows}")
        print(f"    with the index: {fast:.2f} ms   full scan: {slow:.2f} ms   (index is {slow / fast:.1f} times faster)"
              if fast > 0 else f"    with the index: {fast:.2f} ms   full scan: {slow:.2f} ms")

    conn.close()


if __name__ == "__main__":
    main()
