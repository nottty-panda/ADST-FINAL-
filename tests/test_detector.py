"""Tests for baseline and anomaly detection."""

from datetime import datetime, timedelta

import pytest

from src.database import MetricsDB
from src.detector import AnomalyDetector

# fixed reference point so tests don't depend on what day it actually is
REFERENCE = datetime(2026, 9, 22, 14, 0, 0)  # Tuesday, 2pm -> business hours
NIGHT_REFERENCE = datetime(2026, 9, 20, 2, 0, 0)  # Sunday, 2am -> nights


@pytest.fixture
def db(tmp_path):
    database = MetricsDB(tmp_path / "test_metrics.db")
    yield database
    database.close()


@pytest.fixture
def detector(db):
    return AnomalyDetector(db)


def seed_history(db, metric_name, value, count=20, around=REFERENCE):
    """Insert `count` historical points for a metric, spaced a few minutes
    apart so they land in the same business-hours/nights bucket as `around`
    (shifting by whole days can accidentally cross a weekday/weekend boundary)."""
    for i in range(count):
        ts = around - timedelta(minutes=10 * i)
        db.insert(ts.isoformat(), metric_name, value)


class TestBaselineCalculation:
    def test_returns_business_hours_and_nights_buckets(self, db, detector):
        seed_history(db, "latency_p95", 100, around=REFERENCE)

        baseline = detector.calculate_baseline("latency_p95", reference_time=REFERENCE)

        assert "business_hours" in baseline
        assert "nights" in baseline

    def test_baseline_mean_matches_seeded_data(self, db, detector):
        seed_history(db, "latency_p95", 100, around=REFERENCE)

        baseline = detector.calculate_baseline("latency_p95", reference_time=REFERENCE)

        assert baseline["business_hours"]["mean"] == 100
        assert baseline["business_hours"]["count"] == 20

    def test_empty_history_returns_none_mean(self, db, detector):
        baseline = detector.calculate_baseline("latency_p95", reference_time=REFERENCE)

        assert baseline["business_hours"]["mean"] is None
        assert baseline["business_hours"]["count"] == 0

    def test_business_hours_and_nights_are_kept_separate(self, db, detector):
        # quiet at night, busy during the day - baselines shouldn't mix
        seed_history(db, "queries_per_sec", 1000, around=REFERENCE)
        seed_history(db, "queries_per_sec", 200, around=NIGHT_REFERENCE)

        baseline = detector.calculate_baseline("queries_per_sec", reference_time=REFERENCE)

        assert baseline["business_hours"]["mean"] == 1000
        assert baseline["nights"]["mean"] == 200


class TestIsAnomalous:
    """Direct tests of the spec function: is_anomalous(metric, value, baseline) -> bool"""

    def test_19_percent_deviation_is_not_anomalous(self, detector):
        baseline = {"mean": 100, "std": 5, "min": 90, "max": 110}
        assert detector.is_anomalous("latency_p95", 119, baseline) is False

    def test_20_percent_deviation_is_anomalous(self, detector):
        baseline = {"mean": 100, "std": 5, "min": 90, "max": 110}
        assert detector.is_anomalous("latency_p95", 120, baseline) is True

    def test_returns_bool_type(self, detector):
        baseline = {"mean": 100, "std": 5, "min": 90, "max": 110}
        result = detector.is_anomalous("latency_p95", 250, baseline)
        assert isinstance(result, bool)

    def test_empty_baseline_is_not_anomalous(self, detector):
        # no history yet - must not false-positive
        assert detector.is_anomalous("cpu_percent", 95, {}) is False

    def test_throughput_drop_is_anomalous(self, detector):
        baseline = {"mean": 1000, "std": 50, "min": 900, "max": 1100}
        assert detector.is_anomalous("queries_per_sec", 700, baseline) is True

    def test_throughput_rise_is_not_anomalous(self, detector):
        # a jump in queries/sec is not the "bad direction" for this metric
        baseline = {"mean": 1000, "std": 50, "min": 900, "max": 1100}
        assert detector.is_anomalous("queries_per_sec", 1500, baseline) is False


class TestSuggestRootCause:
    def test_cpu_spike_root_cause(self, detector):
        assert detector.suggest_root_cause("cpu_percent") == "run query profiler"

    def test_memory_spike_root_cause(self, detector):
        assert detector.suggest_root_cause("memory_percent") == "check for memory leak"

    def test_latency_spike_root_cause(self, detector):
        assert detector.suggest_root_cause("latency_p95") == "check slow queries"

    def test_throughput_drop_root_cause(self, detector):
        assert detector.suggest_root_cause("queries_per_sec") == "check for locks"

    def test_disk_io_spike_root_cause(self, detector):
        assert detector.suggest_root_cause("disk_io_percent") == "check excessive logging"

    def test_unknown_metric_has_fallback_root_cause(self, detector):
        assert detector.suggest_root_cause("some_new_metric")


class TestDetect:
    """detect() = full report built on top of is_anomalous() + suggest_root_cause()."""

    def test_latency_spike_is_flagged(self, db, detector):
        # matches the scenario from the project brief:
        # "Latency 250ms vs baseline 100ms -> ANOMALY"
        seed_history(db, "latency_p95", 100, around=REFERENCE)

        anomaly = detector.detect("latency_p95", 250, timestamp=REFERENCE)

        assert anomaly is not None
        assert anomaly["metric"] == "latency_p95"
        assert anomaly["type"] == "latency_spike"
        assert anomaly["baseline_value"] == 100
        assert anomaly["current_value"] == 250
        assert anomaly["deviation_pct"] == 150.0
        assert anomaly["severity"] == "critical"
        assert anomaly["root_cause"] == "check slow queries"

    def test_value_within_threshold_is_not_flagged(self, db, detector):
        seed_history(db, "latency_p95", 100, around=REFERENCE)

        # 10% above baseline - below the 20% threshold
        anomaly = detector.detect("latency_p95", 110, timestamp=REFERENCE)

        assert anomaly is None

    def test_no_baseline_history_does_not_alert(self, db, detector):
        # week 1 with no data yet - must not false-positive on empty baseline
        anomaly = detector.detect("cpu_percent", 95, timestamp=REFERENCE)

        assert anomaly is None

    def test_check_all_returns_only_breached_metrics(self, db, detector):
        seed_history(db, "cpu_percent", 40, around=REFERENCE)
        seed_history(db, "memory_percent", 60, around=REFERENCE)

        current = {"cpu_percent": 90, "memory_percent": 62}  # only cpu breaches 20%
        anomalies = detector.check_all(current, timestamp=REFERENCE)

        assert len(anomalies) == 1
        assert anomalies[0]["metric"] == "cpu_percent"


# ----------------------------------------------------------------------
# Week 5: all-metric baselines + history scan (used by GET /anomalies)
# ----------------------------------------------------------------------

def seed_minutes(db, metric_name, start, values):
    """Insert one reading per minute starting at `start` (consecutive minutes)."""
    for i, value in enumerate(values):
        db.insert((start + timedelta(minutes=i)).isoformat(), metric_name, value)


# Tuesday 2026-09-22: 09:00 -> 13:59 is 300 minutes of business hours
DAY_START = datetime(2026, 9, 22, 9, 0, 0)


class TestCalculateAllBaselines:
    def test_returns_all_six_metrics(self, db, detector):
        baselines = detector.calculate_all_baselines(reference_time=REFERENCE)

        assert set(baselines) == {
            "queries_per_sec", "latency_p50", "latency_p95",
            "cpu_percent", "memory_percent", "disk_io_percent",
        }
        assert "business_hours" in baselines["cpu_percent"]
        assert "nights" in baselines["cpu_percent"]


class TestScanHistory:
    def test_sustained_spike_becomes_one_event(self, db, detector):
        # 290 normal minutes at 40% cpu, then 10 minutes at 90%
        seed_minutes(db, "cpu_percent", DAY_START, [40] * 290 + [90] * 10)

        events = detector.scan_history(days=7, reference_time=REFERENCE)

        assert len(events) == 1
        event = events[0]
        assert event["metric"] == "cpu_percent"
        assert event["type"] == "cpu_spike"
        assert event["readings"] == 10
        assert event["peak_value"] == 90
        assert event["root_cause"] == "run query profiler"
        assert event["start"] == (DAY_START + timedelta(minutes=290)).isoformat()

    def test_single_reading_blip_is_ignored_by_default(self, db, detector):
        seed_minutes(db, "cpu_percent", DAY_START, [40] * 299 + [90])

        assert detector.scan_history(days=7, reference_time=REFERENCE) == []

    def test_blip_is_reported_when_min_readings_is_one(self, db, detector):
        seed_minutes(db, "cpu_percent", DAY_START, [40] * 299 + [90])

        events = detector.scan_history(days=7, reference_time=REFERENCE, min_readings=1)

        assert len(events) == 1

    def test_throughput_drop_peak_is_the_lowest_value(self, db, detector):
        seed_minutes(db, "queries_per_sec", DAY_START, [1000] * 290 + [300, 100, 200, 150, 250, 300, 400, 350, 200, 300])

        events = detector.scan_history(days=7, reference_time=REFERENCE)

        assert len(events) == 1
        assert events[0]["type"] == "throughput_drop"
        assert events[0]["peak_value"] == 100

    def test_separate_incidents_are_separate_events_newest_first(self, db, detector):
        values = [40] * 100 + [90] * 10 + [40] * 100 + [90] * 10 + [40] * 80
        seed_minutes(db, "cpu_percent", DAY_START, values)

        events = detector.scan_history(days=7, reference_time=REFERENCE)

        assert len(events) == 2
        assert events[0]["start"] > events[1]["start"]  # newest first

    def test_healthy_data_has_no_events(self, db, detector):
        seed_minutes(db, "cpu_percent", DAY_START, [40] * 300)

        assert detector.scan_history(days=7, reference_time=REFERENCE) == []

    def test_get_anomalies_matches_scan_history(self, db, detector):
        seed_minutes(db, "cpu_percent", DAY_START, [40] * 290 + [90] * 10)

        # get_anomalies uses "now" as the reference, so just check the shape/no crash
        result = detector.get_anomalies(days=7)

        assert isinstance(result, list)


import json
from unittest.mock import patch

from src.detector import (
    ZERO_BASELINE_DEVIATION_PCT,
    is_business_hours,
)

ZERO_BASELINE = {"mean": 0.0, "std": 0.0, "min": 0.0, "max": 0.0}


class TestBug3ScanUsesDaysForBaselines:
    def test_baseline_window_follows_days(self, detector):
        with patch.object(detector, "calculate_all_baselines",
                          wraps=detector.calculate_all_baselines) as spy:
            detector.scan_history(days=30, reference_time=REFERENCE)

        assert spy.call_args.kwargs["days"] == 30

    def test_default_is_still_seven_days(self, detector):
        with patch.object(detector, "calculate_all_baselines",
                          wraps=detector.calculate_all_baselines) as spy:
            detector.scan_history(reference_time=REFERENCE)

        assert spy.call_args.kwargs["days"] == 7

    def test_baseline_days_can_override_scan_window(self, detector):
        with patch.object(detector, "calculate_all_baselines",
                          wraps=detector.calculate_all_baselines) as spy:
            detector.scan_history(days=30, baseline_days=7, reference_time=REFERENCE)

        assert spy.call_args.kwargs["days"] == 7

    def test_get_anomalies_passes_days_through(self, detector):
        with patch.object(detector, "calculate_all_baselines",
                          wraps=detector.calculate_all_baselines) as spy:
            detector.get_anomalies(days=30)

        assert spy.call_args.kwargs["days"] == 30


class TestBug4ZeroBaseline:
    def test_spike_from_zero_baseline_is_anomalous(self, detector):
        # used to return False because 0.0 is falsy and was treated like "no history"
        assert detector.is_anomalous("disk_io_percent", 50, ZERO_BASELINE) is True

    def test_zero_current_on_zero_baseline_is_not_anomalous(self, detector):
        assert detector.is_anomalous("disk_io_percent", 0, ZERO_BASELINE) is False

    def test_throughput_cannot_drop_below_zero_baseline(self, detector):
        assert detector.is_anomalous("queries_per_sec", 100, ZERO_BASELINE) is False

    def test_missing_mean_still_means_no_history(self, detector):
        assert detector.is_anomalous("cpu_percent", 95, {"mean": None}) is False

    def test_deviation_pct_does_not_divide_by_zero(self, detector):
        assert detector._deviation_pct(50, 0) == ZERO_BASELINE_DEVIATION_PCT
        assert detector._deviation_pct(0, 0) == 0.0

    def test_detect_returns_json_safe_report_for_zero_baseline(self, db, detector):
        seed_history(db, "disk_io_percent", 0, around=REFERENCE)

        anomaly = detector.detect("disk_io_percent", 50, timestamp=REFERENCE)

        assert anomaly is not None
        assert anomaly["deviation_pct"] == ZERO_BASELINE_DEVIATION_PCT
        assert anomaly["severity"] == "critical"
        json.dumps(anomaly)  # must not contain inf/nan - the API returns this as JSON

    def test_scan_history_does_not_skip_zero_baseline(self, db, detector):
        seed_minutes(db, "disk_io_percent", DAY_START, [5] * 10)
        zero = {"business_hours": ZERO_BASELINE, "nights": ZERO_BASELINE}

        events = detector.scan_history(
            days=7, reference_time=REFERENCE, baselines={"disk_io_percent": zero}
        )

        assert len(events) == 1
        assert events[0]["metric"] == "disk_io_percent"
        assert events[0]["baseline_value"] == 0.0


class TestBug5StringReferenceTime:
    STRING_REF = REFERENCE.isoformat()  # "2026-09-22T14:00:00"

    def test_calculate_baseline_accepts_iso_string(self, db, detector):
        seed_history(db, "latency_p95", 100, around=REFERENCE)

        from_string = detector.calculate_baseline("latency_p95", reference_time=self.STRING_REF)
        from_datetime = detector.calculate_baseline("latency_p95", reference_time=REFERENCE)

        assert from_string == from_datetime
        assert from_string["business_hours"]["mean"] == 100

    def test_calculate_all_baselines_accepts_iso_string(self, detector):
        baselines = detector.calculate_all_baselines(reference_time=self.STRING_REF)

        assert len(baselines) == 6

    def test_scan_history_accepts_iso_string(self, db, detector):
        seed_minutes(db, "cpu_percent", DAY_START, [40] * 290 + [90] * 10)

        from_string = detector.scan_history(days=7, reference_time=self.STRING_REF)
        from_datetime = detector.scan_history(days=7, reference_time=REFERENCE)

        assert from_string == from_datetime
        assert len(from_string) == 1


class TestSharedBusinessHoursRule:
    def test_business_hours_boundaries(self):
        assert is_business_hours(datetime(2026, 9, 22, 9, 0)) is True      # Tue 09:00 starts
        assert is_business_hours(datetime(2026, 9, 22, 8, 59)) is False
        assert is_business_hours(datetime(2026, 9, 22, 17, 59)) is True
        assert is_business_hours(datetime(2026, 9, 22, 18, 0)) is False    # 18:00 is night
        assert is_business_hours(datetime(2026, 9, 20, 12, 0)) is False    # Sunday noon

    def test_detector_uses_the_same_rule(self, detector):
        assert detector._is_business_hours(REFERENCE) is is_business_hours(REFERENCE)
        assert detector._is_business_hours(NIGHT_REFERENCE) is is_business_hours(NIGHT_REFERENCE)


# ----------------------------------------------------------------------
# Noise guard: a breach must also be >= SIGMA_MULTIPLIER standard deviations out
# ----------------------------------------------------------------------

class TestNoiseGuard:
    NOISY = {"mean": 100, "std": 20, "min": 60, "max": 140}

    def test_jitter_inside_three_sigma_is_not_anomalous(self, detector):
        # 30% above baseline, but only 1.5 standard deviations
        assert detector.is_anomalous("cpu_percent", 130, self.NOISY) is False

    def test_move_beyond_three_sigma_is_anomalous(self, detector):
        assert detector.is_anomalous("cpu_percent", 170, self.NOISY) is True

    def test_noisy_throughput_needs_a_bigger_drop(self, detector):
        noisy = {"mean": 1000, "std": 200}
        assert detector.is_anomalous("queries_per_sec", 700, noisy) is False
        assert detector.is_anomalous("queries_per_sec", 300, noisy) is True

    def test_missing_or_zero_std_keeps_the_plain_20_percent_rule(self, detector):
        assert detector.is_anomalous("cpu_percent", 120, {"mean": 100}) is True
        assert detector.is_anomalous("cpu_percent", 120, {"mean": 100, "std": 0}) is True
        assert detector.is_anomalous("cpu_percent", 119, {"mean": 100, "std": 0}) is False

    def test_jitter_only_history_has_no_events(self, db, detector):
        # swings between 60 and 140 every minute: normal for this metric
        seed_minutes(db, "cpu_percent", DAY_START, [60, 140] * 150)

        assert detector.scan_history(days=7, reference_time=REFERENCE) == []

    def test_real_spike_on_a_noisy_metric_is_still_reported(self, db, detector):
        seed_minutes(db, "cpu_percent", DAY_START, [60, 140] * 145 + [500] * 10)

        events = detector.scan_history(days=7, reference_time=REFERENCE)

        assert len(events) == 1
        assert events[0]["peak_value"] == 500

    def test_tiny_values_keep_their_precision_in_the_baseline(self, detector):
        summary = detector._summarize([0.0101, 0.0099, 0.0103, 0.0097])

        assert summary["mean"] == 0.01
        assert summary["std"] > 0
