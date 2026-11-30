"""Bound the size of the local SQLite file.

The collector writes every frame it receives and one market sample per symbol per minute. For the full
market that is tens of MB a day; windows only need minutes of samples and the dashboard only needs
tick-level replay for recent sessions. Deletion runs in small transactions and only outside market
hours so the collector's own writes never wait on it.
"""
from datetime import datetime, time, timedelta
import logging

from config import KEEP_MARKET_SAMPLES_DAYS, KEEP_MARKET_WINDOWS_DAYS, KEEP_PUT_DAYS, KEEP_STREAM_DAYS
from radar import VN, database

BATCH = 50_000


def quiet_hours(now):
    """Weekend, or outside 08:30-15:30 on weekdays."""
    return now.weekday() >= 5 or not time(8, 30) <= now.time() <= time(15, 30)


def prune(now=None, store=None, keep_samples=KEEP_MARKET_SAMPLES_DAYS, keep_stream=KEEP_STREAM_DAYS,
          keep_put=KEEP_PUT_DAYS):
    """Delete expired rows; returns how many were removed per table."""
    store = store or database
    now = now or datetime.now(VN)
    today = now.date()
    removed = {"market_samples": 0, "stream_events": 0, "stream_put": 0}
    sample_cutoff = (today - timedelta(days=keep_samples)).isoformat()
    # Archive before deleting: valid windows remain available to baselines and outcomes.
    from market_history import archive
    with store() as connection:
        if connection.execute("SELECT 1 FROM market_samples WHERE cutoff<? LIMIT 1", (sample_cutoff,)).fetchone():
            archive(connection, now, rebuild=True, before=sample_cutoff)
    while True:
        with store() as connection:
            count = connection.execute(
                "DELETE FROM market_samples WHERE rowid IN "
                "(SELECT rowid FROM market_samples WHERE cutoff < ? LIMIT ?)", (sample_cutoff, BATCH)).rowcount
        removed["market_samples"] += count
        if count < BATCH:
            break
    for key, kind_filter, keep in (("stream_events", "kind <> 'put'", keep_stream), ("stream_put", "kind = 'put'", keep_put)):
        cutoff = (today - timedelta(days=keep)).isoformat()
        with store() as connection:
            days = [r[0] for r in connection.execute(
                "SELECT DISTINCT day FROM stream_events WHERE day < ? AND " + kind_filter, (cutoff,))]
        for day in days:
            for board in ("HOSE", "HNX", "UPCOM"):
                with store() as connection:
                    removed[key] += connection.execute(
                        "DELETE FROM stream_events WHERE day = ? AND board = ? AND " + kind_filter,
                        (day, board)).rowcount
    with store() as connection:
        cutoff = (today-timedelta(days=KEEP_MARKET_WINDOWS_DAYS)).isoformat()
        connection.execute("DELETE FROM market_windows WHERE day<?", (cutoff,))
        connection.execute("DELETE FROM market_archive_runs WHERE day<?", (cutoff,))
    return removed


def maintain_once(now=None, store=None):
    now = now or datetime.now(VN)
    if not quiet_hours(now):
        return None
    removed = prune(now, store)
    if any(removed.values()):
        logging.info("Dọn dữ liệu cũ: %s", removed)
    return removed
