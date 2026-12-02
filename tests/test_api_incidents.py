import json

import api.main as main


def test_incidents_endpoint_returns_json_and_is_cached(monkeypatch):
    calls = []
    fake = [{"start": "2026-12-01T10:00:00", "end": "2026-12-01T10:10:00", "metrics": ["cpu_percent"],
             "correlated": False, "severity": "critical", "event_count": 1, "root_cause": "x",
             "correlation": {}, "events": []}]
    monkeypatch.setattr(main.detector, "get_incidents", lambda days: calls.append(days) or fake)
    main.incidents_cache.clear()

    first = main.get_incidents(days=2)
    main.get_incidents(days=2)

    body = json.loads(first.body)
    assert first.media_type == "application/json"
    assert body == {"days": 2, "count": 1, "incidents": fake}
    assert calls == [2]  # the second identical request came from the cache
