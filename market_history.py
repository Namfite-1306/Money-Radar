"""Durable five-minute windows, separate from the live monitor's small read window."""
from collections import defaultdict
from datetime import datetime, timedelta
import json
from statistics import median

from radar import VN


def archive(db, now=None, rebuild=False, before=None):
    from market_monitor import VERSION, windows
    now = now or datetime.now(VN)
    initial = not db.execute("SELECT 1 FROM market_archive_runs WHERE version=? LIMIT 1", (VERSION,)).fetchone()
    previous = db.execute("SELECT MAX(cutoff) FROM market_samples WHERE cutoff<?", (now.date().isoformat(),)).fetchone()[0]
    lower_day = "" if rebuild or initial else (previous[:10] if previous else now.date().isoformat())
    groups = db.execute("SELECT DISTINCT substr(cutoff,1,10),board FROM market_samples WHERE cutoff>=? AND cutoff<=? AND cutoff<?",
                        (lower_day, now.isoformat(), before or "9999")).fetchall()
    count = 0
    for day, board in groups:
        stamp = db.execute("SELECT MAX(at) FROM market_samples WHERE board=? AND cutoff>=? AND cutoff<? AND cutoff<=?",
                           (board, day, day+"~", now.isoformat())).fetchone()[0]
        # The last tick can still form a fresh boundary for up to 90 seconds without a new tick.
        mature = min(now, datetime.fromisoformat(stamp)+timedelta(seconds=90)).replace(second=0, microsecond=0)
        marker = stamp+"|"+mature.isoformat()
        old = db.execute("SELECT last_at FROM market_archive_runs WHERE day=? AND board=? AND version=?",
                         (day, board, VERSION)).fetchone()
        if not rebuild and old and old[0] == marker:
            continue
        last = None if rebuild else db.execute(
            "SELECT MAX(slot) FROM market_windows WHERE day=? AND board=? AND version=?",
            (day, board, VERSION)).fetchone()[0]
        lower = (datetime.fromisoformat(day+"T"+last).replace(tzinfo=VN)-timedelta(minutes=6)).isoformat() if last else day
        rows = windows(db.execute("SELECT * FROM market_samples WHERE board=? AND cutoff>=? "
            "AND cutoff<? AND cutoff<=? ORDER BY at", (board, lower, day+"~", now.isoformat())), now)
        db.executemany("INSERT OR REPLACE INTO market_windows VALUES (?,?,?,?,?,?,?,?)",
            [(r["day"], board, r["symbol"], r["slot"], VERSION, r["observed"], json.dumps(r), now.isoformat()) for r in rows])
        count += len(rows)
        if rows:
            db.execute("INSERT OR IGNORE INTO session_observations VALUES (?,?,'SSI archived windows')", (board, day))
        db.execute("INSERT OR REPLACE INTO market_archive_runs VALUES (?,?,?,?)", (day, board, VERSION, marker))
    return count


def apply_baselines(db, rows):
    """Prior dates only; cached windows survive raw retention. Raw fallback is read-only."""
    from market_monitor import VERSION, windows
    from config import MIN_HISTORY, HISTORY_SESSIONS
    for day in sorted({r["day"] for r in rows}):
        selected = [r for r in rows if r["day"] == day]
        keys = {(r["board"], r["symbol"], r["slot"]) for r in selected}
        slots = {key[2] for key in keys}
        prior = defaultdict(list)
        dates = [r[0] for r in db.execute("SELECT DISTINCT day FROM market_windows WHERE day<? AND version=? "
                    "ORDER BY day DESC LIMIT ?", (day, VERSION, HISTORY_SESSIONS))]
        if dates:
            marks = ",".join("?" for _ in slots)
            for record in db.execute("SELECT board,symbol,slot,payload FROM market_windows "
                    "WHERE version=? AND day>=? AND day<? AND slot IN ("+marks+") ORDER BY day",
                    (VERSION, min(dates), day, *sorted(slots))):
                key = record["board"], record["symbol"], record["slot"]
                if key in keys:
                    prior[key].append((json.loads(record["payload"])["day"], json.loads(record["payload"])["turnover"]))
        # Legacy databases may contain samples but no archived windows yet. Do not write on GET.
        missing_days = [tuple(r) for r in db.execute("SELECT DISTINCT substr(s.cutoff,1,10) AS day,s.board FROM market_samples s "
            "WHERE s.cutoff<? AND NOT EXISTS (SELECT 1 FROM market_windows w WHERE w.version=? "
            "AND w.day=substr(s.cutoff,1,10) AND w.board=s.board) "
            "ORDER BY day DESC,s.board LIMIT ?", (day, VERSION, HISTORY_SESSIONS*3))]
        for previous, board in sorted(missing_days):
            if board not in {key[0] for key in keys}:
                continue
            for record in windows(db.execute("SELECT * FROM market_samples WHERE cutoff>=? AND cutoff<? AND board=?",
                                             (previous, previous+"~", board))):
                key = record["board"], record["symbol"], record["slot"]
                if key in keys:
                    prior[key].append((previous, record["turnover"]))
        for row in selected:
            values = [value for _, value in sorted(prior[row["board"], row["symbol"], row["slot"]])][-HISTORY_SESSIONS:]
            row["history"] = len(values)
            row["relative_turnover"] = row["turnover"]/median(values) if len(values) >= MIN_HISTORY else None
    return rows
