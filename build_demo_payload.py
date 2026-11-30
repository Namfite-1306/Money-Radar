"""Regenerate cloud/demo_session.json.gz, the sample session shown when nothing real is available yet.

    python build_demo_payload.py

The page must never open empty. This builds a full-looking synthetic trading day (12 HOSE symbols, 36 sessions of
history, one-minute samples with a strong buyer, a strong seller and calm names) in an empty temporary database
and serves it through the normal dashboard code, so no local SSI data, watchlist or review ends up in the file.
It is plainly labelled a simulation (state "demo"). Rerun and commit it when the dashboard payload changes
shape; test_cloud checks the keys still match.
"""
from contextlib import ExitStack
from datetime import datetime, timedelta
import gzip
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app
import offline_lab
from cloud.demo import FILE
from market_monitor import stored_windows
from market_store import save_catalog, save_indexes
from radar import SYMBOLS, VN, console_utf8, database, demo_snapshots, save_batch

# symbol -> share of classified turnover that is buying, and when a one-sided burst starts (minutes after 09:15)
PROFILES = {"HPG": (.72, 150), "VCB": (.20, 150), "FPT": (.62, None), "MBB": (.56, None)}
BLOCKS = ((9, 15, 11, 30), (13, 0, 14, 30))


def minutes_of(day):
    for h1, m1, h2, m2 in BLOCKS:
        at = datetime(day.year, day.month, day.day, h1, m1, tzinfo=VN)
        end = datetime(day.year, day.month, day.day, h2, m2, tzinfo=VN)
        while at <= end:
            yield at
            at += timedelta(minutes=1)


def sample_rows(day):
    """One-minute cumulative samples for the market monitor, deterministic."""
    random = Random(185)
    rows = []
    for index, symbol in enumerate(SYMBOLS):
        calm = round(Random(index).uniform(.44, .56), 3)   # calm names lean slightly, never exactly 50/50
        bias, burst = PROFILES.get(symbol, (calm, None))
        price = 26000.0 + index * 3150
        turnover = buy = sell = large = 0
        for step, at in enumerate(minutes_of(day)):
            traded = int(random.uniform(.5, 1.5) * 2_000_000_000 * (1 + index / 12))
            side = bias if burst is None or step < burst else min(.95, max(.05, bias + (.2 if bias > .5 else -.2)))
            classified = random.uniform(.7, .95)
            turnover += traded
            buy += int(traded * classified * side)
            sell += int(traded * classified * (1 - side))
            large += int(traded * random.uniform(.1, .3))
            price *= 1 + random.gauss((side - .5) * .0015, .0006)
            stamp = at.isoformat()
            rows.append((stamp, "HOSE", symbol, stamp, "demo", round(price, 1), turnover, buy, sell, large))
    return rows


def prepare(path):
    """Fill an empty database at ``path`` with the synthetic market and return the simulated trading day."""
    snapshots = list(demo_snapshots())
    day = max(s.at.date() for s in snapshots)
    with database(path) as db:
        save_catalog(db, day.isoformat(), {"HOSE": [{"symbol": s, "stockType": "Stock"} for s in SYMBOLS]})
        # A basket so the "sàn hoặc rổ chỉ số" filter has something to filter by.
        save_indexes(db, day.isoformat(), {"VN30": ("HOSE", "VN30")},
                     {"VN30": {("HOSE", s) for s in SYMBOLS if s not in {"MSN", "STB", "VPB", "VCB"}}})
        save_batch(db, [(s.at, s) for s in snapshots])
        db.executemany("INSERT INTO market_samples VALUES (?,?,?,?,?,?,?,?,?,?)", sample_rows(day))
    return day


def lab_patches(path, day):
    """Make the app's simulation source (offline_lab) read the synthetic market instead of the 4-symbol fixture."""
    close = datetime(day.year, day.month, day.day, 14, 31, tzinfo=VN)

    def days(db):
        return [r[0] for r in db.execute("SELECT DISTINCT substr(cutoff,1,10) FROM snapshots ORDER BY 1 DESC")]
    return [patch.object(offline_lab, "demo_store", lambda: database(path)),
            patch.object(offline_lab, "demo_days", days),
            patch.object(offline_lab, "demo_windows", lambda db, d, symbol=None: stored_windows(db, close, d, symbol))]


def build():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "demo.sqlite3"
        day = prepare(path)
        # Own empty database: the dashboard's pipeline block and event store must not read or write the real one.
        with patch.object(app, "database", lambda: database(path)), patch.object(app, "DB", path):
            with ExitStack() as stack:
                for item in lab_patches(path, day):
                    stack.enter_context(item)
                payload = app.dashboard("demo", None, "ALL")
    payload["csrf_token"] = ""
    # Drop anything that came from the local database; keep the shape the page expects (catalog is a mapping).
    payload["pipeline"].update(catalog={"HOSE": len(SYMBOLS)}, latest_daily=None, feed=None, processor=None)
    payload["monitor"]["preferences"] = {"symbols": [], "min_net": 1e9, "min_ratio": .2, "min_coverage": .6,
                                         "enabled": False, "revision": 0, "updated_at": None}
    return payload


def main():
    console_utf8()
    payload = build()
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    FILE.write_bytes(gzip.compress(raw, 9, mtime=0))
    print("Đã ghi {} ({:.0f} KB nén): ngày {}, {} cửa sổ, {} mã theo dõi, {} sự kiện, {} cảnh báo.".format(
        FILE.name, FILE.stat().st_size / 1024, payload["day"], len(payload["rows"]),
        len(payload["monitor"]["stocks"]), len(payload["events"]), len(payload["monitor"]["alerts"])))


if __name__ == "__main__":
    main()
