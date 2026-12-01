# Performance Report

> Every number in this report comes from running the scripts below on the machine described in
> "Test environment". Re-run them after any change to the database or API and update the figures.

## Test environment

- Machine / OS / CPU / RAM: _fill in (e.g. Windows 11, 8 cores, 16 GB)_
- Python version: _fill in_
- Database: SQLite (WAL mode), _N_ rows (`python -m scripts.seed_history --reset --inject`, 7 days of data)
- API: `python -m api.main`, single uvicorn worker, collector running inside it
- Load generator runs on the same machine as the API, so its own CPU use slightly lowers the numbers

## How to reproduce

```powershell
python -m src.profiler                          # query timings
python -m scripts.load_test --requests 10000    # throughput and response times (API must be running)
python -m scripts.memory_test --duration 300    # server memory over 5 minutes (API must be running)
```

Each script prints a block marked `paste into docs/PERFORMANCE.md`. Paste its output into the sections below.

## Query performance (target: under 100 ms)

_Paste the output of `python -m src.profiler`._

## Load test (target: 10,000 requests/min, about 167 req/s)

_Paste the output of `python -m scripts.load_test`, including the per-endpoint table._

Notes to add after you run it:
- Which endpoint is slowest and why (`/anomalies` scans 7 days of history for all 6 metrics, so expect it to be the slowest).
- Whether every endpoint met the 100 ms p95 target, and what you did about any that did not.

## Memory (target: no leak)

_Paste the output of `python -m scripts.memory_test`._ The test watches the memory of the server process (not the test script) and ignores the first 20% of samples, because caches filling up is not a leak.

## Design facts (from the code)

- Connection pool: 5 SQLite connections per `MetricsDB`, handed out through a queue. `:memory:` databases use a single shared connection.
- WAL journal mode, so readers do not block the single writer. Busy timeout 10 s.
- Indexes: `idx_metric_timestamp (metric_name, timestamp DESC)` and `idx_timestamp`.
- Retention cleanup deletes in batches of 1,000 rows and ends its transaction when finished.

## Issues found while testing

- **Dec 1, 2026 — "database is locked":** after cleanup, `delete_old()` returned a pooled connection that still held an open write transaction, so inserts from other connections failed after the 10 s timeout. Fixed by committing after the final batch and rolling back on errors; covered by `test_delete_old_leaves_no_open_transaction`.

## Recommendations

_Write these after you have the measured numbers. Examples of what the numbers could justify: an in-memory TTL cache for `/anomalies` if it misses the 100 ms target, or staying on SQLite if all targets are met with headroom._
