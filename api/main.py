import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Response
from src.collector import MetricsCollector
from src.cache import TTLCache
from src.config import API_HOST, API_PORT, DATABASE_PATH, COLLECTOR_ENABLED, CACHE_TTL_SECONDS, ACCESS_LOG
from src.database import MetricsDB
from src.detector import AnomalyDetector, METRIC_NAMES
import logging

logger = logging.getLogger(__name__)
db = MetricsDB(DATABASE_PATH)
detector = AnomalyDetector(db)

# repeated identical reads are answered from memory for CACHE_TTL_SECONDS (the collector only writes
# every COLLECTION_INTERVAL_SECONDS, so results are at most that stale). 0 turns caching off.
anomalies_cache = TTLCache(ttl_seconds=CACHE_TTL_SECONDS, max_entries=16)
incidents_cache = TTLCache(ttl_seconds=CACHE_TTL_SECONDS, max_entries=16)
metrics_cache = TTLCache(ttl_seconds=CACHE_TTL_SECONDS, max_entries=16)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # run the collector inside the API process so data keeps flowing while the API is up.
    # use a single uvicorn worker, otherwise every worker would start its own collector.
    collector = None
    if COLLECTOR_ENABLED:
        collector = MetricsCollector(DATABASE_PATH, db=db)
        collector.start()
        app.state.collector = collector
    else:
        logger.info("collector disabled (COLLECTOR_ENABLED=false), API is read-only")
    yield
    if collector is not None:
        collector.stop()


app = FastAPI(title="PerformanceAnomalyDetector", lifespan=lifespan)


def _to_json(payload):
    # json.dumps runs in C. FastAPI's own encoder walks a 10,000-row result in pure Python
    # on every single request, which was the main cost of /metrics even when it was cached.
    return json.dumps(payload, default=str)


def _json_response(body):
    return Response(content=body, media_type="application/json")


@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/metrics")
def get_metrics(
        name: str = Query(..., description="metric name"),
        start: str = Query(..., description="start time ISO"),
        end: str = Query(..., description="end time ISO")
):
    """
    get metrics for time range
    example: /metrics?name=latency_p95&start=2026-09-14T00:00:00&end=2026-09-15T00:00:00
    """
    def build():
        results = db.get_metrics(name, start, end)
        return _to_json({
            "metric": name,
            "start": start,
            "end": end,
            "count": len(results),
            "data": [{"ts": ts, "val": val} for ts, val in results]
        })

    try:
        # the cache keeps the finished JSON text, so a cache hit does no per-row work at all
        return _json_response(metrics_cache.get_or_compute((name, start, end), build))
    except Exception as e:
        logger.error(f"query failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/metrics/latest")
def get_latest(name: str = Query(...)):
    """get most recent value for a metric"""
    ts, val = db.get_latest(name)
    if ts is None:
        raise HTTPException(status_code=404, detail=f"no data for {name}")
    return {"metric": name, "ts": ts, "val": val}

@app.get("/anomalies")
def get_anomalies(days: int = Query(7, ge=1, le=30, description="how many days back to scan")):
    """
    anomaly events found in the last N days (consecutive bad readings grouped
    into one event), newest first. each has severity + a root-cause hint.
    example: /anomalies?days=7
    """
    def scan():
        anomalies = detector.get_anomalies(days=days)
        return _to_json({"days": days, "count": len(anomalies), "anomalies": anomalies})

    try:
        return _json_response(anomalies_cache.get_or_compute(days, scan))
    except Exception as e:
        logger.error(f"anomaly scan failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/incidents")
def get_incidents(days: int = Query(7, ge=1, le=30, description="how many days back to scan")):
    """
    anomaly events merged into incidents: events that overlap in time (CPU and latency spiking
    together) become one incident with a combined root cause and how closely the metrics moved
    together. newest first.
    example: /incidents?days=7
    """
    def scan():
        incidents = detector.get_incidents(days=days)
        return _to_json({"days": days, "count": len(incidents), "incidents": incidents})

    try:
        return _json_response(incidents_cache.get_or_compute(days, scan))
    except Exception as e:
        logger.error(f"incident scan failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/baseline")
def get_baseline(name: str = Query(..., description="metric name"), days: int = Query(7, ge=1, le=30)):
    """normal (baseline) values for a metric, split business_hours vs nights"""
    if name not in METRIC_NAMES:
        raise HTTPException(status_code=404, detail=f"unknown metric {name}, expected one of {METRIC_NAMES}")
    return {"metric": name, "days": days, "baseline": detector.calculate_baseline(name, days=days)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=API_HOST, port=API_PORT, access_log=ACCESS_LOG)
