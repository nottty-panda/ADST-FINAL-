from datetime import datetime, timedelta

import pytest

from src.correlation import build_incidents, pair_correlations, pearson
from src.database import MetricsDB
from src.detector import AnomalyDetector

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

REFERENCE = datetime(2026, 12, 1, 18, 0)  # a Tuesday
DATA_START = REFERENCE - timedelta(minutes=300)  # 13:00, so all data is inside business hours


def event(metric, start, end, severity="critical", root_cause="check something"):
    return {
        "metric": metric,
        "start": f"2026-12-01T{start}:00",
        "end": f"2026-12-01T{end}:00",
        "severity": severity,
        "root_cause": root_cause,
    }


def seed(db, metric, normal, spikes=None):
    """300 one-minute readings; spikes = {(first_minute, last_minute_exclusive): value}"""
    for minute in range(300):
        value = normal
        for (low, high), spike in (spikes or {}).items():
            if low <= minute < high:
                value = spike
        db.insert((DATA_START + timedelta(minutes=minute)).isoformat(), metric, value)


@pytest.fixture
def db():
    database = MetricsDB(":memory:")
    yield database
    database.close()


# ---------------------------------------------------------------------------
# grouping events into incidents
# ---------------------------------------------------------------------------

class TestBuildIncidents:
    def test_no_events_no_incidents(self):
        assert build_incidents([]) == []

    def test_overlapping_events_become_one_incident(self):
        incidents = build_incidents([
            event("latency_p95", "10:02", "10:12"),
            event("cpu_percent", "10:00", "10:10"),
        ])

        assert len(incidents) == 1
        incident = incidents[0]
        assert incident["metrics"] == ["cpu_percent", "latency_p95"]
        assert incident["correlated"] is True
        assert incident["start"] == "2026-12-01T10:00:00"
        assert incident["end"] == "2026-12-01T10:12:00"
        assert incident["event_count"] == 2
        assert "CPU is saturated" in incident["root_cause"]

    def test_events_far_apart_stay_separate_and_newest_comes_first(self):
        incidents = build_incidents([
            event("cpu_percent", "10:00", "10:10"),
            event("memory_percent", "12:00", "12:10"),
        ])

        assert [i["metrics"] for i in incidents] == [["memory_percent"], ["cpu_percent"]]

    def test_events_within_the_gap_are_merged_but_not_beyond_it(self):
        close = build_incidents([event("cpu_percent", "10:00", "10:10"), event("latency_p95", "10:14", "10:20")])
        far = build_incidents([event("cpu_percent", "10:00", "10:10"), event("latency_p95", "10:16", "10:20")])

        assert len(close) == 1
        assert len(far) == 2

    def test_highest_severity_wins(self):
        incidents = build_incidents([
            event("cpu_percent", "10:00", "10:10", severity="warning"),
            event("latency_p95", "10:00", "10:10", severity="critical"),
            event("memory_percent", "10:00", "10:10", severity="info"),
        ])

        assert incidents[0]["severity"] == "critical"

    def test_single_event_is_not_correlated_and_keeps_its_own_cause(self):
        incident = build_incidents([event("cpu_percent", "10:00", "10:10", root_cause="run query profiler")])[0]

        assert incident["correlated"] is False
        assert incident["root_cause"] == "run query profiler"
        assert incident["correlation"] == {}

    def test_unknown_combination_lists_the_individual_causes(self):
        incident = build_incidents([
            event("memory_percent", "10:00", "10:10", root_cause="check for memory leak"),
            event("disk_io_percent", "10:02", "10:10", root_cause="check excessive logging"),
        ])[0]

        assert incident["root_cause"] == "check for memory leak; check excessive logging"

    def test_p50_and_p95_latency_are_one_kind_of_problem(self):
        incident = build_incidents([
            event("latency_p50", "10:00", "10:10", root_cause="check slow queries"),
            event("latency_p95", "10:00", "10:10", root_cause="check slow queries"),
        ])[0]

        assert incident["root_cause"] == "check slow queries"

    def test_cpu_latency_and_throughput_together_mean_overload(self):
        incident = build_incidents([
            event("cpu_percent", "10:00", "10:10"),
            event("latency_p95", "10:00", "10:10"),
            event("queries_per_sec", "10:00", "10:10"),
        ])[0]

        assert "overloaded" in incident["root_cause"]

    def test_latency_with_throughput_drop_points_at_locks(self):
        incident = build_incidents([event("latency_p95", "10:00", "10:10"), event("queries_per_sec", "10:00", "10:10")])[0]

        assert "lock contention" in incident["root_cause"]

    def test_second_event_of_the_same_metric_extends_the_incident(self):
        incidents = build_incidents([
            event("cpu_percent", "10:00", "10:10"),
            event("cpu_percent", "10:12", "10:20"),
        ])

        assert len(incidents) == 1
        assert incidents[0]["metrics"] == ["cpu_percent"]
        assert incidents[0]["end"] == "2026-12-01T10:20:00"


# ---------------------------------------------------------------------------
# Pearson correlation
# ---------------------------------------------------------------------------

class TestPearson:
    def test_perfectly_related_series(self):
        assert pearson([1, 2, 3, 4, 5], [2, 4, 6, 8, 10]) == pytest.approx(1.0)

    def test_perfectly_opposite_series(self):
        assert pearson([1, 2, 3, 4, 5], [10, 8, 6, 4, 2]) == pytest.approx(-1.0)

    def test_flat_series_cannot_be_measured(self):
        assert pearson([1, 2, 3, 4, 5], [7, 7, 7, 7, 7]) is None

    def test_too_few_points_cannot_be_measured(self):
        assert pearson([1, 2, 3], [1, 2, 3]) is None


# ---------------------------------------------------------------------------
# correlation measured on real readings, and the detector entry point
# ---------------------------------------------------------------------------

class TestPairCorrelations:
    def test_metrics_that_spike_together_are_strongly_correlated(self, db):
        seed(db, "cpu_percent", 40, {(200, 210): 90})
        seed(db, "latency_p95", 100, {(200, 210): 300})

        result = pair_correlations(db, ["cpu_percent", "latency_p95"], "2026-12-01T16:20:00", "2026-12-01T16:29:00")

        assert result["cpu_percent~latency_p95"] > 0.95

    def test_a_flat_metric_is_left_out(self, db):
        seed(db, "cpu_percent", 40, {(200, 210): 90})
        seed(db, "memory_percent", 60)

        result = pair_correlations(db, ["cpu_percent", "memory_percent"], "2026-12-01T16:20:00", "2026-12-01T16:29:00")

        assert result == {}


class TestGetIncidents:
    def test_end_to_end(self, db):
        seed(db, "cpu_percent", 40, {(200, 210): 90})
        seed(db, "latency_p95", 100, {(200, 210): 300})
        seed(db, "memory_percent", 50, {(100, 110): 80})

        incidents = AnomalyDetector(db).get_incidents(days=7, reference_time=REFERENCE)

        assert len(incidents) == 2
        newest, oldest = incidents

        assert newest["metrics"] == ["cpu_percent", "latency_p95"]
        assert newest["correlated"] is True
        assert "CPU is saturated" in newest["root_cause"]
        assert newest["correlation"]["cpu_percent~latency_p95"] > 0.9
        assert newest["event_count"] == 2

        assert oldest["metrics"] == ["memory_percent"]
        assert oldest["correlated"] is False
        assert oldest["root_cause"] == "check for memory leak"

    def test_a_quiet_system_has_no_incidents(self, db):
        seed(db, "cpu_percent", 40)

        assert AnomalyDetector(db).get_incidents(days=7, reference_time=REFERENCE) == []
