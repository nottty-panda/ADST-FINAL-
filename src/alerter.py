"""Email alert formatting and delivery (real SMTP, with a console fallback)."""
import json
import logging
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from src import config

logger = logging.getLogger(__name__)


def format_alert(metric_name: str, baseline: float, current: float, severity: str) -> str:
    """Build a readable alert message for an anomaly."""
    deviation = current - baseline
    pct = (deviation / baseline * 100) if baseline else 0
    direction = "above" if deviation >= 0 else "below"

    return (
        f"[{severity.upper()}] Anomaly detected in '{metric_name}'\n"
        f"Baseline: {baseline}\n"
        f"Current:  {current}\n"
        f"Deviation: {abs(deviation):.2f} ({abs(pct):.1f}%) {direction} baseline"
    )


def send_alert_mock(metric_name: str, baseline: float, current: float, severity: str) -> None:
    """Mock alert sender: prints to the console instead of sending a real email."""
    print("=== MOCK EMAIL ALERT ===")
    print(format_alert(metric_name, baseline, current, severity))
    print("=========================")


# ----------------------------------------------------------------------
# Real email via SMTP
# ----------------------------------------------------------------------

def _recipients():
    return [a.strip() for a in config.ALERT_TO.split(",") if a.strip()]


def smtp_configured() -> bool:
    """True when enough SMTP settings exist to attempt a real email."""
    return bool(config.SMTP_HOST and config.ALERT_FROM and _recipients())


def send_alert_email(metric_name: str, baseline: float, current: float, severity: str) -> bool:
    """Send one alert email over SMTP. Returns True on success, False on any failure."""
    if not smtp_configured():
        logger.warning("SMTP is not configured, email not sent")
        return False

    msg = EmailMessage()
    msg["Subject"] = f"[{severity.upper()}] {metric_name} anomaly"
    msg["From"] = config.ALERT_FROM
    msg["To"] = ", ".join(_recipients())
    msg.set_content(format_alert(metric_name, baseline, current, severity))

    try:
        if config.SMTP_PORT == 465:
            # implicit TLS
            server = smtplib.SMTP_SSL(
                config.SMTP_HOST, config.SMTP_PORT, timeout=10,
                context=ssl.create_default_context(),
            )
        else:
            # plain connection upgraded with STARTTLS (port 587)
            server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=10)

        with server:
            if config.SMTP_PORT != 465:
                server.starttls(context=ssl.create_default_context())
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)

        logger.info("alert email sent for %s (%s)", metric_name, severity)
        return True
    except Exception as exc:
        # an alert failing must never crash the caller
        logger.error("alert email failed: %s", exc)
        return False


def send_alert(metric_name: str, baseline: float, current: float, severity: str) -> bool:
    """Send a real email when SMTP is configured, otherwise print the mock alert."""
    if smtp_configured():
        return send_alert_email(metric_name, baseline, current, severity)
    send_alert_mock(metric_name, baseline, current, severity)
    return False


# ----------------------------------------------------------------------
# Only alert once per event
# ----------------------------------------------------------------------

def _state_file() -> Path:
    return Path(config.DATABASE_PATH).parent / "alerted_events.json"


def _event_key(event: dict) -> str:
    return f"{event['metric']}|{event['start']}"


def _load_seen() -> set:
    try:
        return set(json.loads(_state_file().read_text()))
    except (OSError, ValueError):
        return set()


def _save_seen(seen: set) -> None:
    try:
        path = _state_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(seen)))
    except OSError as exc:
        logger.error("could not save alert state: %s", exc)


def alert_new_critical(events: list) -> list:
    """Alert for each critical event not alerted before. Returns the events handled."""
    seen = _load_seen()
    handled = []
    for event in events:
        if str(event.get("severity", "")).lower() != "critical":
            continue
        key = _event_key(event)
        if key in seen:
            continue
        send_alert(event["metric"], event["baseline_value"], event["peak_value"], event["severity"])
        seen.add(key)
        handled.append(event)
    if handled:
        _save_seen(seen)
    return handled


if __name__ == "__main__":
    send_alert("latency", 120, 340, "high")