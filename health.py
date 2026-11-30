"""Collector health check for Task Scheduler or a manual look.

    python health.py [--notify]

Exit code 0 = healthy or outside market hours, 1 = collector needs attention.
With --notify a Telegram message is sent (at most once per 30 minutes) when it does.
"""
import argparse
from datetime import datetime, time, timedelta

from radar import DB, VN, console_utf8, database

OPEN, CLOSE = time(9, 0), time(15, 5)
FEED_STALE = timedelta(seconds=120)
DATA_STALE = timedelta(minutes=10)
EVENTS_STALE = timedelta(minutes=5)
NOTIFY_EVERY = timedelta(minutes=30)
BAD_STATES = {"auth_error", "stopped", "retrying", "connecting"}


def market_open(now):
    return now.weekday() < 5 and OPEN <= now.time() <= CLOSE


def age(now, stamp):
    return now - datetime.fromisoformat(stamp) if stamp else None


def assess(now, feed, last_snapshot, last_events):
    """Return (ok, [problems]). ``feed`` is (state, at) or None; the others are ISO stamps or None."""
    if not market_open(now):
        return True, []
    problems = []
    if feed is None:
        return False, ["Bộ thu chưa từng ghi trạng thái."]
    state, at = feed
    elapsed = age(now, at)
    if state in BAD_STATES:
        problems.append("Trạng thái bộ thu: " + state + ".")
    if elapsed is None or elapsed > FEED_STALE:
        problems.append("Bộ thu không cập nhật trạng thái trong {} giây.".format(
            "?" if elapsed is None else int(elapsed.total_seconds())))
    since_data = age(now, last_snapshot)
    # Only meaningful once the market has been open a while (first window needs 15 minutes).
    expect_data = time(9,30)<=now.time()<=time(11,40) or now.time()>=time(13,10)
    if expect_data and (since_data is None or since_data > DATA_STALE):
        problems.append("Không có mẫu nội phiên mới trong 10 phút.")
    since_events = age(now, last_events)
    if now.time() >= time(9, 30) and (since_events is None or since_events > EVENTS_STALE):
        problems.append("Bộ phát hiện sự kiện không chạy trong 5 phút.")
    return not problems, problems


def read(connection):
    tables={row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    feed = connection.execute("SELECT state, at FROM feed WHERE id = 1").fetchone()
    stamps = [connection.execute("SELECT MAX(at) FROM " + table).fetchone()[0]
              for table in ("snapshots", "market_samples") if table in tables]
    snapshot = max((stamp for stamp in stamps if stamp), default=None)
    workers = dict(connection.execute("SELECT name,at FROM workflow_runs WHERE name IN ('events','market_events')")) if "workflow_runs" in tables else {}
    # Both detectors are required after the upgrade; a fresh foreign worker cannot hide a stalled market worker.
    events = min(workers.values()) if set(workers) == {"events", "market_events"} else None
    return (tuple(feed) if feed else None), snapshot, events


def should_notify(connection, now):
    row = connection.execute("SELECT at FROM workflow_runs WHERE name = 'health_alert'").fetchone()
    return not row or now - datetime.fromisoformat(row[0]) >= NOTIFY_EVERY


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notify", action="store_true")
    args = parser.parse_args(argv)
    console_utf8()
    now = datetime.now(VN)
    if not DB.is_file():
        print("Chưa có cơ sở dữ liệu SSI.")
        return 1
    with database() as connection:
        ok, problems = assess(now, *read(connection))
    if ok:
        print("OK" + ("" if market_open(now) else " (ngoài giờ giao dịch)"))
        return 0
    print("\n".join(problems))
    if args.notify:
        from radar import load_env
        from telegram_alerts import send, settings
        load_env()
        config = settings()
        with database() as connection:
            if config and should_notify(connection, now):
                try:
                    send(*config, "Radar: bộ thu cần kiểm tra · " + now.strftime("%H:%M") + "\n" + "\n".join(problems))
                    connection.execute("INSERT OR REPLACE INTO workflow_runs VALUES ('health_alert', ?, 0, 0)",
                                       (now.isoformat(),))
                except (OSError, ValueError):
                    print("Không gửi được Telegram.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
