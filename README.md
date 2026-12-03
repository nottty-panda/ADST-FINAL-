![CI](https://github.com/almostidle/performance-anomaly-detector/actions/workflows/ci.yml/badge.svg)

# performance-anomaly-detector

Detects unusual database behavior — latency spikes, CPU/memory anomalies, throughput drops — and alerts before they become production incidents.

Built by a 3 Person Team.

## Features

- **Collector**: samples six metrics every 60 seconds and stores them in SQLite (`queries_per_sec`, `latency_p50`, `latency_p95`, `cpu_percent`, `memory_percent`, `disk_io_percent`).
- **Detector**: computes baselines (business hours vs nights) and groups consecutive bad readings into anomaly events with a severity and a root-cause hint.
- **REST API** (FastAPI): metrics, latest values, anomalies and baselines.
- **Dashboard** (Streamlit): charts and anomaly cards.
- **CLI** (Click): status, history, metrics, baseline and anomalies from the terminal.

## Project structure

```
api/         FastAPI app (api/main.py)
cli/         Click CLI (cli/commands.py)
dashboard/   Streamlit dashboard (dashboard/app.py)
src/         collector, detector, database, alerter, config, SQL files
scripts/     seed_history, load_test, memory_test
tests/       pytest suite
docs/        API, deployment, schema, performance, index analysis, integration notes
```

## Setup

Requires Python 3.11+.

```bash
git clone https://github.com/nottty-panda/ADST-FINAL-.git
cd ADST-FINAL-

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env             # Windows: copy .env.example .env
```

## Configuration (.env)

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_PATH` | `./data/metrics.db` | SQLite database file |
| `COLLECTION_INTERVAL_SECONDS` | `60` | How often the collector samples metrics |
| `METRICS_RETENTION_DAYS` | `30` | Rows older than this are deleted by cleanup |
| `LOG_LEVEL` | `DEBUG` | Python logging level |
| `API_HOST` | `localhost` | Host the API binds to (use `0.0.0.0` in Docker) |
| `API_PORT` | `8000` | API port |

The dashboard and CLI also read `API_URL` (for example `http://localhost:8000`). If it is not set, they build the URL from `API_HOST` and `API_PORT`.

## Load demo data

The sample data ends on Oct 15, so `/anomalies` looks empty until you reseed:

```bash
python -m scripts.seed_history --reset --inject
```

## Run

Run each in its own terminal, from the repo root.

**API**
```bash
python -m api.main
```
Then open http://localhost:8000/docs for the interactive docs and http://localhost:8000/health for a health check.

**Collector**
```bash
python -m src.collector
```
When run directly, this stops after about 2 minutes. For continuous collection, use Docker (`docker compose up`).

**Dashboard**
```bash
streamlit run dashboard/app.py
```
Opens at http://localhost:8501.

**CLI** (the API must be running)
```bash
python -m cli.commands status
python -m cli.commands history --days 7
python -m cli.commands metrics cpu_percent --hours 6
python -m cli.commands baseline cpu_percent
python -m cli.commands anomalies --days 7
python -m cli.commands anomalies --alert
```

## API endpoints

| Endpoint | Description |
|---|---|
| `GET /health` | Health check |
| `GET /metrics?name=&start=&end=` | Metric values in a time range (ISO timestamps) |
| `GET /metrics/latest?name=` | Most recent value of a metric |
| `GET /anomalies?days=7` | Anomaly events in the last N days (1-30) |
| `GET /baseline?name=&days=7` | Baseline for a metric (business hours vs nights) |

Full details and example responses are in `docs/API.md`.

## Run with Docker

```bash
cp .env.example .env
docker compose up --build
```

- API: http://localhost:8000
- Dashboard: http://localhost:8501

Stop with `docker compose down`. Data is kept in the `metrics-data` volume; add `-v` to delete it.

## Run the tests

```bash
pytest
```

With coverage:

```bash
pip install pytest-cov
pytest --cov=src --cov=api --cov-report=term-missing
```

## Documentation

- `docs/API.md`: every endpoint, with parameters and example responses
- `docs/DEPLOYMENT.md`: deployment, runbook and troubleshooting
- `docs/SCHEMA.md`: database schema
- `docs/PERFORMANCE.md`: performance results
- `docs/INDEX_ANALYSIS.md`: index analysis
- `docs/INTEGRATION.md`: integration notes
- `DECISIONS.md`: architecture decisions

## License

See `LICENSE`.