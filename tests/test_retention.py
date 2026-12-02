from datetime import datetime, timedelta

import src.retention as retention
from src.database import MetricsDB
from src.retention import count_expired, run_retention


def _db_with_rows(tmp_path, old=30, recent=10):
    db = MetricsDB(str(tmp_path / "retention.db"))
    old_ts = (datetime.now() - timedelta(days=45)).isoformat()
    new_ts = (datetime.now() - timedelta(days=1)).isoformat()
    for _ in range(old):
        db.insert(old_ts, "cpu_percent", 1.0)
    for _ in range(recent):
        db.insert(new_ts, "cpu_percent", 1.0)
    return db


def _row_count(db):
    conn = db.pool.get_connection()
    try:
        return conn.execute("SELECT COUNT(*) FROM metrics").fetchone()[0]
    finally:
        db.pool.release_connection(conn)


def test_count_expired_counts_only_old_rows(tmp_path):
    db = _db_with_rows(tmp_path)
    assert count_expired(db, days=30) == 30
    assert count_expired(db, days=60) == 0
    db.close()


def test_run_retention_deletes_only_old_rows(tmp_path):
    db = _db_with_rows(tmp_path)

    assert run_retention(db, days=30) == 30
    assert _row_count(db) == 10
    db.close()


def test_run_retention_on_nothing_to_delete(tmp_path):
    db = _db_with_rows(tmp_path, old=0)
    assert run_retention(db, days=30) == 0
    assert _row_count(db) == 10
    db.close()


def test_dry_run_deletes_nothing(tmp_path, monkeypatch):
    db = _db_with_rows(tmp_path)
    db.close()
    monkeypatch.setattr(retention, "DATABASE_PATH", str(tmp_path / "retention.db"))

    assert retention.main(["--days", "30", "--dry-run"]) == 30

    check = MetricsDB(str(tmp_path / "retention.db"))
    assert _row_count(check) == 40
    check.close()


def test_main_deletes_old_rows(tmp_path, monkeypatch):
    db = _db_with_rows(tmp_path)
    db.close()
    monkeypatch.setattr(retention, "DATABASE_PATH", str(tmp_path / "retention.db"))

    assert retention.main(["--days", "30"]) == 30

    check = MetricsDB(str(tmp_path / "retention.db"))
    assert _row_count(check) == 10
    check.close()
