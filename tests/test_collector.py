import pytest
from src.collector import MetricsCollector

@pytest.fixture
def collector():
    collector = MetricsCollector(":memory:")
    yield collector
    collector.stop()

def test_synthetic_data_valid(collector):
    """should generate realistic data"""
    ts, metrics = collector.get_synthetic_data()
    
    # check ranges make sense
    assert 800 <= metrics["queries_per_sec"] <= 1200
    assert 30 <= metrics["cpu_percent"] <= 70
    assert 50 <= metrics["memory_percent"] <= 80

def test_collection_cycle(collector):
    """should collect all 6 metrics"""
    collector.collect()
    
    cursor = collector.db.conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM metrics")
    count = cursor.fetchone()[0]
    assert count >= 6  # all 6 metrics inserted


def test_system_data_valid():
    """real source: 6 metrics, non-negative, percents capped at 100"""
    pytest.importorskip("psutil")
    from src.detector import METRIC_NAMES

    c = MetricsCollector(":memory:", source="system")
    try:
        ts, metrics = c.get_system_data()
        assert set(metrics) == set(METRIC_NAMES)
        assert all(v >= 0 for v in metrics.values())
        for name in ("cpu_percent", "memory_percent", "disk_io_percent"):
            assert metrics[name] <= 100
        assert metrics["latency_p95"] >= metrics["latency_p50"]
        assert metrics["queries_per_sec"] > 0
    finally:
        c.stop()


def test_synthetic_source_still_works():
    c = MetricsCollector(":memory:", source="synthetic")
    try:
        c.collect()
        assert c.db.conn.execute("SELECT COUNT(*) FROM metrics").fetchone()[0] == 6
    finally:
        c.stop()


def test_unknown_source_rejected():
    with pytest.raises(ValueError):
        MetricsCollector(":memory:", source="bogus")
