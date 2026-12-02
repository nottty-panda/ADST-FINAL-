from datetime import datetime, timedelta

import pytest

import src.detector as detector_module
from src.database import MetricsDB
from src.detector import AnomalyDetector, is_weekend

# Dec 2026: Thu 3rd, Fri 4th, Sat 5th, Sun 6th
THURSDAY_EVENING = datetime(2026, 12, 3, 19, 0)  # weekday, outside business hours
SATURDAY_MORNING = datetime(2026, 12, 5, 8, 0)
REFERENCE = datetime(2026, 12, 6, 12, 0)  # Sunday noon


@pytest.fixture
def db():
    database = MetricsDB(":memory:")
    yield database
    database.close()


def seed(db, metric, start, normal, spikes=None, count=400):
    """count one-minute readings from start; spikes = {(first_minute, last_minute_exclusive): value}"""
    for minute in range(count):
        value = normal
        for (low, high), spike in (spikes or {}).items():
            if low <= minute < high:
                value = spike
        db.insert((start + timedelta(minutes=minute)).isoformat(), metric, value)


class TestBuckets:
    def test_is_weekend(self):
        assert is_weekend(datetime(2026, 12, 5, 12, 0)) is True
        assert is_weekend(datetime(2026, 12, 7, 12, 0)) is False

    def test_baseline_splits_weeknights_and_weekends(self, db):
        seed(db, "cpu_percent", THURSDAY_EVENING, 100, count=100)
        seed(db, "cpu_percent", SATURDAY_MORNING, 40, count=100)

        baseline = AnomalyDetector(db).calculate_baseline("cpu_percent", reference_time=REFERENCE)

        assert baseline["weeknights"]["mean"] == 100 and baseline["weeknights"]["count"] == 100
        assert baseline["weekends"]["mean"] == 40 and baseline["weekends"]["count"] == 100
        assert baseline["business_hours"]["count"] == 0
        # the general nights baseline still holds every off-hours reading
        assert baseline["nights"]["count"] == 200

    def test_business_hours_can_be_changed(self, monkeypatch):
        tuesday_830 = datetime(2026, 12, 1, 8, 30)
        assert detector_module.is_business_hours(tuesday_830) is False

        monkeypatch.setattr(detector_module, "BUSINESS_HOURS_START", 8)
        assert detector_module.is_business_hours(tuesday_830) is True


class TestWeekendBaseline:
    def test_a_weekend_spike_is_found_against_the_weekend_baseline(self, db):
        # weekday nights run at 100, weekends at 40. A weekend reading of 70 is +75% for a weekend, but would
        # look normal next to the mixed off-hours average (about 70), so only the weekend baseline catches it.
        seed(db, "cpu_percent", THURSDAY_EVENING, 100)
        seed(db, "cpu_percent", SATURDAY_MORNING, 40, spikes={(200, 210): 70})

        events = AnomalyDetector(db).scan_history(days=7, reference_time=REFERENCE)

        assert len(events) == 1
        assert events[0]["metric"] == "cpu_percent"
        assert events[0]["bucket"] == "weekends"
        assert events[0]["baseline_value"] == pytest.approx(40.75)

    def test_a_weeknight_spike_uses_the_weeknight_baseline(self, db):
        seed(db, "cpu_percent", THURSDAY_EVENING, 100, spikes={(200, 210): 160})
        seed(db, "cpu_percent", SATURDAY_MORNING, 40)

        events = AnomalyDetector(db).scan_history(days=7, reference_time=REFERENCE)

        assert len(events) == 1
        assert events[0]["bucket"] == "weeknights"

    def test_too_little_weekend_data_falls_back_to_nights(self, db):
        seed(db, "cpu_percent", THURSDAY_EVENING, 40, count=400)
        seed(db, "cpu_percent", SATURDAY_MORNING, 40, spikes={(40, 50): 90}, count=60)  # only 60 weekend readings

        events = AnomalyDetector(db).scan_history(days=7, reference_time=REFERENCE)

        assert len(events) == 1
        assert events[0]["bucket"] == "nights"

    def test_detect_uses_the_weekend_baseline_when_it_has_enough_data(self, db):
        detector = AnomalyDetector(db)
        baseline = {
            "business_hours": {"mean": 50, "std": 2, "count": 500},
            "nights": {"mean": 70, "std": 30, "count": 800},
            "weeknights": {"mean": 100, "std": 2, "count": 400},
            "weekends": {"mean": 40, "std": 2, "count": 400},
        }
        saturday_noon = datetime(2026, 12, 5, 12, 0)

        result = detector.detect("cpu_percent", 70, timestamp=saturday_noon, baseline=baseline)

        assert result is not None
        assert result["bucket"] == "weekends"
        assert result["baseline_value"] == 40

    def test_detect_falls_back_to_nights_without_enough_weekend_data(self, db):
        detector = AnomalyDetector(db)
        baseline = {
            "business_hours": {"mean": 50, "std": 2, "count": 500},
            "nights": {"mean": 70, "std": 30, "count": 800},
            "weekends": {"mean": 40, "std": 2, "count": 20},
        }

        result = detector.detect("cpu_percent", 70, timestamp=datetime(2026, 12, 5, 12, 0), baseline=baseline)

        assert result is None  # 70 is normal for the general nights baseline
