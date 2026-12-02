# Index Analysis

## Current indexes

1. `idx_metric_timestamp` on (`metric_name`, `timestamp DESC`)
2. `idx_timestamp` on (`timestamp`)

## Query plans

The plans below come from `EXPLAIN QUERY PLAN` run against the real schema (`src/sql/schema.sql`) and the real query files in `src/sql/`.

### get_metrics (range query)

```sql
SELECT timestamp, value FROM metrics
WHERE metric_name = ? AND timestamp BETWEEN ? AND ?
ORDER BY timestamp ASC
```

**Plan:** `SEARCH metrics USING INDEX idx_metric_timestamp (metric_name=? AND timestamp>? AND timestamp<?)`

SQLite jumps straight to the metric and reads only the timestamps inside the requested window, with no full table scan and no
separate sort step. Measured: about 11 ms for a 7-day range of about 10,000 rows, 1 ms for 1 day (see `docs/PERFORMANCE.md`).

### get_latest

```sql
SELECT timestamp, value FROM metrics
WHERE metric_name = ?
ORDER BY timestamp DESC
LIMIT 1
```

**Plan:** `SEARCH metrics USING INDEX idx_metric_timestamp (metric_name=?)`

The composite index stores timestamps newest first, so the answer is the first index entry for the metric (about 0.01 ms).

### get_all_at_time

```sql
SELECT metric_name, value FROM metrics WHERE timestamp = ?
```

**Plan:** `SEARCH metrics USING INDEX idx_timestamp (timestamp=?)`

### delete_old (retention cleanup)

The cleanup runs in batches of 1,000 rows so the database stays responsive:

```sql
DELETE FROM metrics
WHERE id IN (SELECT id FROM metrics WHERE timestamp < ? LIMIT 1000)
```

**Plan:** `SEARCH metrics USING COVERING INDEX idx_timestamp (timestamp<?)` finds the oldest ids, then
`SEARCH metrics USING INTEGER PRIMARY KEY (rowid=?)` deletes them.

## Do the anomaly queries need another index?

No. The anomaly scan reads each metric with the `get_metrics` query above, which already uses `idx_metric_timestamp`, so no extra
index (a "schema v1.1") is needed. The scan itself takes about 200 ms for 7 days of data because of the work done in Python
(baselines, comparing readings, grouping events), not because of missing indexes. That cost is handled by caching the result
(see `docs/INTEGRATION.md`).

## How to check a query plan

```python
from src.database import MetricsDB

db = MetricsDB("./data/demo.db")
sql = """EXPLAIN QUERY PLAN
         SELECT timestamp, value FROM metrics
         WHERE metric_name = 'latency_p95' AND timestamp BETWEEN '2026-12-01' AND '2026-12-02'
         ORDER BY timestamp ASC"""
for row in db.conn.execute(sql):
    print(row[3])
```

If a plan shows `SCAN metrics` instead of `SEARCH`, the query is reading the whole table. Rebuild the indexes and check again:

```sql
REINDEX idx_metric_timestamp;
REINDEX idx_timestamp;
```
