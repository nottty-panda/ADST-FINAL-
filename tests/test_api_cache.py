"""The API endpoints reuse cached results for identical requests, and answer with JSON."""
import json

import api.main as main


def test_anomalies_scan_runs_once_for_repeated_requests(monkeypatch):
    calls = []
    monkeypatch.setattr(main.detector, "get_anomalies", lambda days: calls.append(days) or [])
    main.anomalies_cache.clear()

    first = main.get_anomalies(days=3)
    second = main.get_anomalies(days=3)
    main.get_anomalies(days=4)

    assert first.media_type == "application/json"
    assert json.loads(first.body) == json.loads(second.body) == {"days": 3, "count": 0, "anomalies": []}
    assert calls == [3, 4]  # days=3 scanned once, days=4 is a different request


def test_metrics_query_runs_once_for_repeated_requests(monkeypatch):
    calls = []
    monkeypatch.setattr(main.db, "get_metrics", lambda name, start, end: calls.append(name) or [("t", 1.0)])
    main.metrics_cache.clear()

    response = main.get_metrics(name="cpu_percent", start="a", end="b")
    main.get_metrics(name="cpu_percent", start="a", end="b")

    body = json.loads(response.body)
    assert body["count"] == 1 and body["data"] == [{"ts": "t", "val": 1.0}]
    assert calls == ["cpu_percent"]
