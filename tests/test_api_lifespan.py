from fastapi.testclient import TestClient

import api.main as main


class DummyCollector:
    instances = []

    def __init__(self, db_path, db=None, source=None):
        self.started = False
        self.stopped = False
        DummyCollector.instances.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


def test_collector_starts_and_stops_with_api(monkeypatch):
    DummyCollector.instances.clear()
    monkeypatch.setattr(main, "MetricsCollector", DummyCollector)
    monkeypatch.setattr(main, "COLLECTOR_ENABLED", True)

    with TestClient(main.app) as client:
        assert client.get("/health").status_code == 200
        assert DummyCollector.instances[0].started
    assert DummyCollector.instances[0].stopped


def test_collector_can_be_disabled(monkeypatch):
    DummyCollector.instances.clear()
    monkeypatch.setattr(main, "MetricsCollector", DummyCollector)
    monkeypatch.setattr(main, "COLLECTOR_ENABLED", False)

    with TestClient(main.app) as client:
        assert client.get("/health").status_code == 200
    assert DummyCollector.instances == []
