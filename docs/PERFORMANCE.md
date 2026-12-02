# Performance Report

> Every number in this report was measured by the scripts in `src/` and `scripts/` on the machine described
> below (Dec 2, 2026). Re-run them after any change to the database or API and update the figures.

## Test environment

- Machine: Windows laptop, 12th Gen Intel Core i5-1235U (10 cores), 16 GB RAM
- Python 3.13.7
- Database: SQLite (WAL mode), about 61,000 rows (7 days of seeded data, `python -m scripts.seed_history --reset --inject`)
- API: `python -m api.main`, one uvicorn process, collector running inside it, access log off for the load test (`ACCESS_LOG=false`)
- The load generator runs on the same machine as the API, so the two compete for CPU and the figures are conservative

## How to reproduce

```powershell
$env:DATABASE_PATH="./data/demo.db"; $env:DATA_SOURCE="synthetic"; $env:ACCESS_LOG="false"
python -m scripts.seed_history --reset --inject
python -m src.profiler                                      # query timings
python -m api.main                                          # terminal 1
python -m scripts.load_test --requests 10000 --workers 50   # terminal 2: throughput and response times
python -m scripts.memory_test --duration 120                # terminal 2: server memory
```

## Query performance (target: under 100 ms)

Measured with `python -m src.profiler`, 61,038 rows, 200 runs per query:

- `get_metrics (7 days)`: avg 10.65ms, p95 12.02ms, max 15.46ms, 10146 rows returned [OK]
- `get_metrics (1 day)`: avg 0.98ms, p95 1.29ms, max 2.28ms, 1506 rows returned [OK]
- `get_latest`: avg 0.01ms, p95 0.01ms, max 0.09ms, 1 rows returned [OK]
- `get_all_at_time`: avg 0.01ms, p95 0.02ms, max 0.13ms, 6 rows returned [OK]

All four database queries are far under the 100 ms target. The slowest is the 7-day range query, at about 11 ms for
roughly 10,000 rows. The indexed lookups take about 0.01 ms.

## Load test (target: 10,000 requests/min, about 167 req/s)

Final run, `python -m scripts.load_test --requests 10000 --workers 50`:

- 10,000 requests, 50 workers: **821 req/s** (49,276 req/min) measured over 12.2 s, about 4.9 times the target
- Success rate: 100.00% (10,000 of 10,000)

```
  endpoint            count      avg      p50      p95      p99      max
  ALL                 10000     60.5     19.0    215.5    262.3    370.9
  /health              2500     17.1     15.6     31.6     43.3    168.5
  /metrics             2500    186.4    184.8    251.4    286.2    370.9
  /metrics/latest      2500     17.1     15.8     31.2     46.9    174.9
  /anomalies           2500     21.4     15.9     32.5    257.4    366.7
```

Lighter run, `--requests 1000 --workers 20`: **694 req/s**, 100% success.

```
  endpoint            count      avg      p50      p95      p99      max
  ALL                  1000     28.4      8.5     87.9    235.1    327.6
  /health               250      7.8      7.0     14.8     20.9     31.8
  /metrics              250     69.9     71.4     95.9    104.2    128.7
  /metrics/latest       250      7.8      7.2     15.1     23.2     31.5
  /anomalies            250     27.9      7.6    229.5    313.9    327.6
```

### Result against the targets

| Target | Result |
|---|---|
| 10,000 requests/min | PASS: 49,276 requests/min (821 req/s) |
| p95 under 100 ms, `/health`, `/metrics/latest` | PASS: about 15 ms at 20 workers, about 31 ms at 50 workers |
| p95 under 100 ms, `/anomalies` | PASS at 50 workers (32.5 ms); FAIL in the 1,000-request run (229.5 ms), see notes |
| p95 under 100 ms, `/metrics` (7 days) | PASS at 20 workers (95.9 ms); FAIL at 50 workers (251.4 ms), see notes |

### Notes

- **`/metrics` is the slowest endpoint at load.** The 7-day query returns about 9,500 to 10,000 readings, roughly
  533 KB of JSON per response. The database query itself takes 11 ms (above), so the time at 50 parallel clients is
  spent building and moving that much data, on a machine that is also running the load generator.
- **The `/anomalies` p95 of 229.5 ms in the 1,000-request run is a cold start.** The first call scans 7 days for all 6
  metrics (about 200 ms) while the first 20 workers wait for it. Those 20 requests are 8% of that endpoint's 250 requests,
  enough to lift its p95. After the first scan, requests are served from memory: 32.5 ms p95 in the 10,000-request run.
- **Cached answers can be up to `CACHE_TTL_SECONDS` (30 s) old.** The collector writes every 60 s by default, so this is acceptable.

## How the numbers improved

All three runs use `--requests 1000 --workers 20` on the same data.

| Version | Throughput | Avg | p95 | p99 |
|---|---|---|---|---|
| 1. Original (`async def` endpoints with blocking SQLite calls) | 11 req/s | 1,754 ms | 3,288 ms | 3,492 ms |
| 2. Endpoints run in worker threads + TTL cache for `/anomalies` and `/metrics` | 41 req/s | 486 ms | 795 ms | 1,040 ms |
| 3. Cache stores finished JSON text + access log off | 694 req/s | 28.4 ms | 87.9 ms | 235.1 ms |

- **Version 1:** the endpoints were `async def` but called SQLite directly, so one slow request (`/anomalies`, about
  200 ms) held up every other request, including `/health`, which took as long as `/anomalies`.
- **Version 2:** plain `def` endpoints run in FastAPI's worker threads, and `src/cache.py` keeps the results of
  expensive reads for 30 s. Concurrent misses are computed once, not once per client.
- **Version 3:** FastAPI converts a 10,000-row result to JSON in pure Python on every request, even when the data was cached.
  The cache now stores the finished JSON text, so a cache hit does no per-row work.

## Memory (target: no leak)

Measured with `python -m scripts.memory_test --duration 120` on the version-2 code, before the JSON-text cache
was added (it keeps at most 16 + 16 cached responses, so its memory use is bounded):

- Server process, 120 s of steady traffic (1,028 requests): 50 MB at start, 68 MB at end, peak 69 MB
- Growth after warm-up: 0.27 MB/min (limit 1.0 MB/min), no leak detected

The memory test watches the server process, not the test script, and ignores the first 20% of samples, because
loading code and filling caches is not a leak. The first 10 seconds took the server from 50 MB to 66 MB, and it stayed
between 66.7 and 68.6 MB for the rest of the run.

## Design facts (from the code)

- Connection pool: 5 SQLite connections per `MetricsDB`, handed out through a queue. `:memory:` databases use a single shared connection.
- WAL journal mode, so readers do not block the single writer. Busy timeout 10 s.
- Indexes: `idx_metric_timestamp (metric_name, timestamp DESC)` and `idx_timestamp`.
- Retention cleanup deletes in batches of 1,000 rows and ends its transaction when finished.
- API endpoints are plain `def`, so FastAPI runs the blocking database work in its thread pool.
- `src/cache.py`: thread-safe TTL cache, at most 16 entries per endpoint, `CACHE_TTL_SECONDS` (default 30, 0 turns it off).

## Issues found while testing

- **"database is locked" after cleanup:** `delete_old()` returned a pooled connection that still held an open write
  transaction, so inserts from other connections failed after the 10 s timeout. Fixed by committing after the final batch
  and rolling back on errors. Covered by `test_delete_old_leaves_no_open_transaction`.
- **Fake benchmark numbers:** the first version of this report contained figures that no script produced. The load test
  also divided by a fixed 60 seconds, did not report p95 or p99, and used a hardcoded date range, and the memory test
  measured its own process. All three scripts were rewritten and now report only measured values.
- **Slow API under parallel load:** found by the load test and fixed in two steps (table above).

## Recommendations

1. **Downsample or paginate long range queries.** A chart does not need 10,000 points. Returning at most about 1,000
   points (or adding a `limit`/`step` parameter) would cut the `/metrics` response from 533 KB to about 50 KB and bring its
   p95 under 100 ms at 50 parallel clients.
2. **Pre-compute the anomaly scan** right after each collection, so even the first request after a restart is served from memory.
3. **SQLite is enough at this scale.** One writer (the collector) and many readers is the case WAL mode is built for, and
   the database queries are under 15 ms. Moving to Postgres is only worth considering with several collectors or machines.
4. **Run a single API process.** The collector runs inside it, so more uvicorn workers would start more collectors writing at once.
5. **For a fairer benchmark,** run the load generator on a second machine.
