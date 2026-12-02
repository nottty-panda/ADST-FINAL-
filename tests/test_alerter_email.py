"""Tests for real SMTP alerts (smtplib is faked, nothing is sent)."""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from src import alerter, config

EVENT = {
    "metric": "cpu_percent",
    "start": "2026-10-21T11:50:00",
    "baseline_value": 55.0,
    "peak_value": 92.1,
    "severity": "critical",
}


class FakeSMTP:
    sent = []
    started_tls = False
    logged_in = None

    def __init__(self, host, port, timeout=None, **kwargs):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, **kwargs):
        FakeSMTP.started_tls = True

    def login(self, user, password):
        FakeSMTP.logged_in = (user, password)

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


@pytest.fixture
def smtp_on(monkeypatch, tmp_path):
    FakeSMTP.sent, FakeSMTP.started_tls, FakeSMTP.logged_in = [], False, None
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.test")
    monkeypatch.setattr(config, "SMTP_PORT", 587)
    monkeypatch.setattr(config, "SMTP_USER", "user")
    monkeypatch.setattr(config, "SMTP_PASSWORD", "pass")
    monkeypatch.setattr(config, "ALERT_FROM", "alerts@test.com")
    monkeypatch.setattr(config, "ALERT_TO", "a@test.com, b@test.com")
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "metrics.db"))
    monkeypatch.setattr(alerter.smtplib, "SMTP", FakeSMTP)


def test_not_configured_falls_back_to_mock(monkeypatch, capsys):
    monkeypatch.setattr(config, "SMTP_HOST", "")
    assert alerter.smtp_configured() is False
    assert alerter.send_alert("cpu_percent", 50, 90, "critical") is False
    assert "MOCK EMAIL ALERT" in capsys.readouterr().out


def test_email_is_sent_with_tls_and_login(smtp_on):
    assert alerter.send_alert_email("cpu_percent", 50, 90, "critical") is True
    msg = FakeSMTP.sent[0]
    assert msg["Subject"] == "[CRITICAL] cpu_percent anomaly"
    assert msg["From"] == "alerts@test.com"
    assert "a@test.com" in msg["To"] and "b@test.com" in msg["To"]
    assert "cpu_percent" in msg.get_content()
    assert FakeSMTP.started_tls is True
    assert FakeSMTP.logged_in == ("user", "pass")


def test_smtp_failure_returns_false_instead_of_crashing(smtp_on, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(alerter.smtplib, "SMTP", boom)
    assert alerter.send_alert_email("cpu_percent", 50, 90, "critical") is False


def test_only_new_critical_events_are_alerted(smtp_on):
    warning = dict(EVENT, metric="latency_p95", severity="warning")

    first = alerter.alert_new_critical([EVENT, warning])
    assert [e["metric"] for e in first] == ["cpu_percent"]  # warning skipped
    assert len(FakeSMTP.sent) == 1

    second = alerter.alert_new_critical([EVENT, warning])  # same event again
    assert second == []
    assert len(FakeSMTP.sent) == 1

    later = dict(EVENT, start="2026-10-22T09:00:00")  # a new event
    assert len(alerter.alert_new_critical([later])) == 1
    assert len(FakeSMTP.sent) == 2