# Architecture Decisions

Short records of the main design choices and the reasons behind them.

## 1. SQLite as the database

**Decision:** Store metrics in a single SQLite file (`data/metrics.db`).

**Why**
- No separate server to install or run, so setup and demos are one command.
- The workload is small: six metrics, one reading per minute each, about 8,600 rows per day.
- The schema is one table with indexes on `(metric_name, timestamp DESC)` and `timestamp`, which fit our queries (latest value, and values in a time range).

**Trade-offs**
- One writer at a time. We reduce the impact with WAL mode (see decision 3).
- Not suited to many collectors writing at once. A server database such as PostgreSQL would be the next step.

## 2. APScheduler for collection

**Decision:** Run the collector with APScheduler's `BackgroundScheduler`, on an interval job (default 60 seconds).

**Why**
- It runs inside the Python process: no cron, no extra service.
- The interval is configurable through `COLLECTION_INTERVAL_SECONDS`.
- `replace_existing=True` on the job id prevents duplicate jobs.

**Trade-offs**
- Collection stops if the process stops, and there is no catch-up for missed runs. For this project that is fine, because a gap in data is not harmful.

## 3. Connection pooling and WAL mode

**Decision:** `MetricsDBPool` keeps 5 SQLite connections in a queue. Each connection uses `PRAGMA journal_mode=WAL` and a 10 second timeout.

**Why**
- The API (several requests at once) and the collector use the database at the same time. Reusing connections avoids reconnecting on every call.
- WAL mode lets readers keep working while a write happens, so the dashboard does not block on the collector.
- `check_same_thread=False` is needed because FastAPI handles requests on different threads. The queue makes sure a connection is used by one caller at a time.
- For `:memory:` databases (used in tests) the pool uses a single shared connection, because each in-memory connection would otherwise be a separate empty database.

**Trade-offs**
- Writes are still serialized. If a connection is not released, other callers wait, so every use releases the connection in a `finally` block.

## 4. 20% deviation threshold

**Decision:** A reading is anomalous when it is at least 20% away from its baseline mean (`DEVIATION_THRESHOLD = 0.20`). Throughput (`queries_per_sec`) is flagged only when it drops. All other metrics are flagged only when they rise.

**Why**
- The generated normal data varies by roughly 10 to 15%, so 20% sits above normal noise and below real incidents.
- A simple percentage is easy to explain and to tune, compared with a statistical test.
- Direction matters: a higher throughput or a lower latency is not a problem.

**Trade-offs**
- A fixed percentage can be too sensitive for very stable metrics and too loose for very noisy ones. The constant is in one place (`src/detector.py`) so it is easy to change.

## 5. Separate baselines for business hours and nights

**Decision:** Compute baselines separately for business hours (Monday to Friday, 09:00 to 18:00) and for all other times.

**Why**
- Load is naturally higher in the working day. One combined baseline would flag every morning as an anomaly and miss real problems at night.

**Trade-offs**
- Holidays count as normal weekdays. Weekday and weekend baselines could be split further as future work.

## 6. Grouping readings into events

**Decision:** Bad readings within 5 minutes of each other form one event. An event needs at least 5 readings to be reported.

**Why**
- One incident would otherwise produce dozens of separate alerts.
- Requiring 5 readings (about 5 minutes) filters out one-off blips.

## 7. Severity levels

**Decision:** `critical` for 50% or more deviation, `warning` for 30% to under 50%, and `info` for 20% to under 30%.

**Why**
- Gives the dashboard, CLI and alerts a simple way to rank incidents, based on the same deviation number that triggers detection.

## 8. Retention in batches

**Decision:** Delete rows older than `METRICS_RETENTION_DAYS` (default 30), in batches of 1,000 rows, committing after each batch.

**Why**
- One large delete would hold the write lock for a long time and block the collector. Small batches release it between steps.

## 9. SQL kept in separate files

**Decision:** Queries live in `src/sql/*.sql` and are loaded by `database.py`.

**Why**
- Keeps SQL out of the Python code and makes the queries easy to read and review on their own.

## 10. Stack for each layer

**Decision:** FastAPI for the API, Streamlit for the dashboard, and Click for the CLI.

**Why**
- FastAPI gives typed parameters, validation (for example `days` between 1 and 30) and automatic docs at `/docs`.
- Streamlit builds a charted dashboard with very little code.
- Click gives a clean command line. The CLI and dashboard are thin clients that only call the API, so the logic lives in one place.