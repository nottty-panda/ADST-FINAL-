# System Integration Guide

How the collector, database, detector, API, dashboard and CLI fit together, and how to configure and run them.

## Architecture overview

```
+---------------------+   writes every COLLECTION_INTERVAL_SECONDS
|  MetricsCollector   |   (started and stopped by the API process)
| (APScheduler)       |
+----------+----------+
           |
           v
+---------------------+       +-------------------+
|  MetricsDB (SQLite) | <-----|  AnomalyDetector  |
|  pool + WAL mode    |       +---------+---------+
+----------+----------+                 |
           |          +-----------------+
           v          v
     +--------------------+
     |  FastAPI (api/main)|  TTL cache for /anomalies and /metrics
     +---------+----------+
               |
      +--------+---------+
      v                  v
+-------------+    +-------------+
|  Streamlit  |    |  Click CLI  |
|  dashboard  |    |             |
+-------------+    +-------------+
```

## Running it

```powershell
python -m api.main        # starts the API and, inside the same process, the collector
streamlit run dashboard/app.py
python -m cli.commands status
```

- The collector runs **inside the API process**. Use a single uvicorn worker, otherwise every worker would start its own collector.
- `COLLECTOR_ENABLED=false` starts a read-only API (no collector).
- Keep demo data and real data in separate database files by setting `DATABASE_PATH` (for example `./data/demo.db` and `./data/real.db`).

## Data sources

| `DATA_SOURCE` | What the collector records |
|---|---|
| `system` (default) | `cpu_percent`, `memory_percent` and `disk_io_percent` from the host (via `psutil`); `queries_per_sec`, `latency_p50` and `latency_p95` from timing 50 small queries against the metrics database on every collection |
| `synthetic` | random but realistic values (used for demos and tests) |

If `psutil` is missing, the collector falls back to `synthetic` and logs a warning. Disk I/O is the throughput since the last
collection as a percentage of `DISK_IO_MAX_MBPS`.

## API endpoints

| Endpoint | Purpose | Wiring |
|---|---|---|
| `GET /health` | liveness probe, returns `{"status": "ok"}` | none |
| `GET /metrics?name=&start=&end=` | raw readings in a time range, for charts | `db.get_metrics()`, cached |
| `GET /metrics/latest?name=` | most recent reading of a metric | `db.get_latest()`, index `idx_metric_timestamp` |
| `GET /anomalies?days=7` | grouped anomaly events, newest first | `detector.get_anomalies()`, cached |
| `GET /incidents?days=7` | anomaly events merged into incidents, with a combined root cause and correlations | `detector.get_incidents()`, cached |
| `GET /baseline?name=&days=7` | normal values for a metric, split `business_hours` and `nights` | `detector.calculate_baseline()` |

Endpoints are plain `def` functions, so FastAPI runs the blocking database work in its thread pool.

**Caching.** `/anomalies` and `/metrics` keep their finished JSON text for `CACHE_TTL_SECONDS` (default 30, `0` turns it off), keyed
by the request parameters. Concurrent cache misses are computed once. Results can therefore be up to 30 seconds old, which is fine
because the collector writes every 60 seconds by default.

## How anomalies are detected

1. **Baseline:** the mean and standard deviation of the last 7 days, calculated separately for:
   - `business_hours`: Monday to Friday, 09:00 to 18:00 (change with `BUSINESS_HOURS_START` and `BUSINESS_HOURS_END`),
   - `weeknights`: Monday to Friday outside business hours,
   - `weekends`: Saturday and Sunday,
   - `nights`: every hour outside weekday business hours, weekends included. This is the general off-hours baseline.

   A reading is compared with the baseline of its own kind of time. If `weeknights` or `weekends` has fewer than 300 readings
   (for example in the first days of data), the reading is compared with `nights` instead. Each event reports the baseline it used in its `bucket` field.
2. **A reading counts as a breach when both are true:**
   - it is at least 20% away from the baseline mean (a rise for every metric, a drop for `queries_per_sec`), and
   - it is at least 3 standard deviations away from the mean (`SIGMA_MULTIPLIER`), so normal jitter on noisy metrics is ignored.
3. **Events:** breaches less than 5 minutes apart are merged into one event, and the history scan only reports events with at least
   5 breaching readings, which removes one-off blips.
4. **Severity** by size of the deviation: `critical` at 50% or more, `warning` at 30% or more, otherwise `info`.
5. **Root cause hint** per metric: slow queries (latency), locks (throughput drop), query profiler (CPU), memory leak (memory),
   excessive logging (disk I/O).

Limitation: the history scan learns "normal" from the same window it scans. If more than about 10% of that window is anomalous,
the anomalies inflate the standard deviation and can hide themselves.

## Correlated incidents (`src/correlation.py`)

One real problem often shows up in several metrics at once. `GET /incidents` merges anomaly events that overlap in time
(or are less than 5 minutes apart) into a single incident:

- `metrics`: every metric involved, and `correlated`: `true` when there is more than one.
- `severity`: the highest severity of the events in it.
- `root_cause`: a combined explanation for known combinations, for example CPU + latency means "CPU is saturated and queries are
  slowing down", latency + throughput drop means "look for lock contention", memory + latency means "memory pressure". Other
  combinations list the individual hints.
- `correlation`: the Pearson correlation (-1 to 1) of each pair of metrics, measured on the readings from 30 minutes before
  to 30 minutes after the incident. A value near 1 means the two metrics moved together. A pair is left out when it cannot be
  measured (flat series or fewer than 5 shared readings).
- `events`: the underlying events, the same objects `/anomalies` returns.

`/anomalies` is unchanged.

## Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_PATH` | `./data/metrics.db` | SQLite file |
| `COLLECTION_INTERVAL_SECONDS` | `60` | how often the collector records the 6 metrics |
| `METRICS_RETENTION_DAYS` | `30` | rows older than this are deleted |
| `LOG_LEVEL` | `DEBUG` | Python logging level |
| `API_HOST` / `API_PORT` | `localhost` / `8000` | where the API listens |
| `DATA_SOURCE` | `system` | `system` or `synthetic` |
| `BUSINESS_HOURS_START` / `BUSINESS_HOURS_END` | `9` / `18` | weekday working hours (0 to 24) used to split the baselines |
| `COLLECTOR_ENABLED` | `true` | start the collector together with the API |
| `DISK_IO_MAX_MBPS` | `200` | disk throughput that counts as 100% busy |
| `CACHE_TTL_SECONDS` | `30` | API cache lifetime, `0` = off |
| `ACCESS_LOG` | `true` | one log line per HTTP request (turn off for load tests) |

## Database contract

- Metrics stored: `queries_per_sec` (a drop is an anomaly), `latency_p50`, `latency_p95`, `cpu_percent`, `memory_percent` and
  `disk_io_percent` (a rise is an anomaly).
- `MetricsDB.get_metrics(name, start, end)` returns a list of `(timestamp_iso, value)` tuples, oldest first.
- Values must be 0 or more; the schema rejects negative numbers.

## Retention and cleanup

`src/retention.py` deletes readings older than `METRICS_RETENTION_DAYS`, in batches of 1,000 rows so the database is never locked for long.

- The collector runs it automatically every 100 collections.
- By hand: `python -m src.retention --dry-run` counts the rows that would go, `python -m src.retention` deletes them,
  and `--days N` changes the cutoff.
- Seeded demo data older than the retention period is deleted too. Reseed with `python -m scripts.seed_history --reset --inject`.
