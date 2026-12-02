# Deployment and Runbook

## Requirements

- Python 3.11+ (local run), or Docker with Docker Compose (container run)
- Free ports: 8000 (API) and 8501 (dashboard)

## Configuration

Copy the example file and edit it if needed:

```bash
cp .env.example .env
```

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_PATH` | `./data/metrics.db` | SQLite database file |
| `COLLECTION_INTERVAL_SECONDS` | `60` | Seconds between collections |
| `METRICS_RETENTION_DAYS` | `30` | Older rows are deleted by cleanup |
| `LOG_LEVEL` | `DEBUG` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `API_HOST` | `localhost` | Address the API binds to. Use `0.0.0.0` in Docker |
| `API_PORT` | `8000` | API port |
| `API_URL` | built from host and port | Where the dashboard and CLI find the API |

Never commit `.env`. It is listed in `.gitignore`.

## Option A: Run with Docker

```bash
docker compose up --build
```

Services:

| Service | What it does | URL |
|---|---|---|
| `api` | FastAPI server | http://localhost:8000 |
| `dashboard` | Streamlit dashboard | http://localhost:8501 |
| `collector` | Collects metrics every 60 seconds | none |

Data is stored in the `metrics-data` Docker volume, which is shared by the `api` and `collector` services.

Useful commands:

```bash
docker compose up -d --build     # start in the background
docker compose ps                # show service status
docker compose logs -f api       # follow one service's logs
docker compose restart collector # restart one service
docker compose down              # stop (data is kept)
docker compose down -v           # stop and DELETE the data volume
```

## Option B: Run locally

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Start each in its own terminal, from the repo root:

```bash
python -m api.main                    # API
python -m src.collector               # collector (see note below)
streamlit run dashboard/app.py        # dashboard
```

Start the API first so the dashboard and CLI have something to talk to.

> Note: when run directly, `python -m src.collector` stops by itself after about 2 minutes. For a long-running local collector, use the Docker `collector` service.

## Reseeding the demo data

The sample data ends on Oct 15, so `/anomalies` looks empty until you reseed. Run this before every demo:

```bash
# local
python -m scripts.seed_history --reset --inject

# Docker
docker compose exec api python -m scripts.seed_history --reset --inject
```

- `--reset` deletes all existing metrics first.
- `--inject` plants two test incidents: a CPU and latency spike about 6 hours ago, and a throughput drop about 2 hours ago.
- `--days N` sets how many days of history to create (default 7).

Check it worked:

```bash
curl "http://localhost:8000/anomalies?days=7"
```

## Health check

```bash
curl http://localhost:8000/health
```

Expected: `{"status": "ok"}`. The Docker `api` service runs this check automatically.

## Checking logs

| Where | How |
|---|---|
| Docker | `docker compose logs -f api` (also `dashboard`, `collector`) |
| Local | Output appears in the terminal where each process runs |

Set `LOG_LEVEL=DEBUG` in `.env` to see each collected value (`✓ cpu_percent: 52.31`) and each detector comparison. Set `LOG_LEVEL=INFO` to quiet it down. The collector logs a `cleanup: N rows deleted` line every 100 collections.

## Backup and reset

```bash
# back up the Docker database
docker compose cp api:/app/data/metrics.db ./metrics-backup.db

# local: just copy the file
cp ./data/metrics.db ./metrics-backup.db
```

To start from an empty database, stop everything and delete the data (`docker compose down -v` for Docker, or delete `./data/metrics.db` for a local run).

## Common errors

| Symptom | Cause | Fix |
|---|---|---|
| CLI prints `Cannot reach API at http://localhost:8000. Is it running?` | API is not running, or wrong port | Start the API. Check `API_PORT` and `API_URL` |
| `/anomalies` returns `"count": 0` and the dashboard looks empty | Stored data is old or missing | Reseed (see above) |
| `/metrics/latest` returns 404 `no data for ...` | The collector has not written anything yet | Start the collector or reseed |
| Dashboard shows a connection error | The dashboard cannot reach the API | Start the API. In Docker, `API_URL` must be `http://api:8000` (already set in compose) |
| API works inside Docker but not from your browser | `API_HOST` is `localhost` inside the container | Set `API_HOST=0.0.0.0` (already set in compose) |
| `ModuleNotFoundError: No module named 'src'` | Command was run from the wrong folder or as a plain script | Run from the repo root using `python -m ...` |
| `Address already in use` / port in use | Another process uses 8000 or 8501 | Stop it, or change `API_PORT` / the Streamlit port |
| `database is locked` | Many writers at once, or a stuck process | Stop extra collectors (only one should run) and retry. The database uses WAL mode with a 10 second timeout |
| Collector container keeps restarting | Crash on start, often a missing package | Run `docker compose logs collector` and read the error |
| Collector data grows without limit | Cleanup is not running | Check for `cleanup:` lines in the collector logs. Check `METRICS_RETENTION_DAYS` |

## Startup checklist (before a demo)

1. `docker compose up -d --build` (or start the API, collector and dashboard locally).
2. `curl http://localhost:8000/health` returns `ok`.
3. Reseed: `python -m scripts.seed_history --reset --inject`.
4. Open http://localhost:8501 and check that anomalies appear.
5. Run `python -m cli.commands status` to confirm the CLI works.