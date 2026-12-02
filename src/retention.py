"""Data retention: delete metrics older than RETENTION_DAYS.

The collector calls run_retention() every 100 collections. You can also run it by hand:

    python -m src.retention --dry-run     # only count the rows that would be deleted
    python -m src.retention               # delete them
    python -m src.retention --days 14     # use a different cutoff
"""
import argparse
import logging
from datetime import datetime, timedelta

from src.config import DATABASE_PATH, RETENTION_DAYS
from src.database import MetricsDB

logger = logging.getLogger(__name__)


def count_expired(db, days=RETENTION_DAYS):
    """How many rows are older than `days` days."""
    cutoff = (datetime.now() - timedelta(days=days)).isoformat()
    conn = db.pool.get_connection()
    try:
        return conn.execute("SELECT COUNT(*) FROM metrics WHERE timestamp < ?", (cutoff,)).fetchone()[0]
    finally:
        db.pool.release_connection(conn)


def run_retention(db, days=RETENTION_DAYS):
    """Delete rows older than `days` days (in batches, see MetricsDB.delete_old). Returns rows deleted."""
    deleted = db.delete_old(days=days)
    logger.info("retention: removed %s rows older than %s days", deleted, days)
    return deleted


def main(argv=None):
    parser = argparse.ArgumentParser(description="Delete metrics older than the retention period")
    parser.add_argument("--days", type=int, default=RETENTION_DAYS, help="keep this many days (default: METRICS_RETENTION_DAYS)")
    parser.add_argument("--dry-run", action="store_true", help="only count, do not delete")
    args = parser.parse_args(argv)

    db = MetricsDB(DATABASE_PATH)
    try:
        if args.dry_run:
            count = count_expired(db, args.days)
            print(f"{count} rows are older than {args.days} days (dry run, nothing deleted)")
            return count
        deleted = run_retention(db, args.days)
        print(f"deleted {deleted} rows older than {args.days} days")
        return deleted
    finally:
        db.close()


if __name__ == "__main__":
    main()
