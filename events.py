"""Reproducible event evidence and an optimistic, audited local review workflow."""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
from statistics import mean

from config import AI_CUTOFF, MAX_SIGNAL_EVENTS, MIN_EVENT_NET, MIN_WINDOW_VALUE, VERSION
from radar import VN

# AI_CUTOFF is a screening score, not a probability or a buy/sell recommendation.
STATES = {"new", "reviewing", "verified", "dismissed"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS radar_events (
 id TEXT PRIMARY KEY, source TEXT NOT NULL, day TEXT NOT NULL, board TEXT NOT NULL,
 symbol TEXT NOT NULL, slot TEXT NOT NULL, fingerprint TEXT NOT NULL,
 evidence TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS radar_events_session ON radar_events(source, day);
CREATE TABLE IF NOT EXISTS event_evidence_versions (
 event_id TEXT NOT NULL REFERENCES radar_events(id), fingerprint TEXT NOT NULL,
 evidence TEXT NOT NULL, recorded_at TEXT NOT NULL,
 PRIMARY KEY (event_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS event_reviews (
 event_id TEXT PRIMARY KEY REFERENCES radar_events(id), state TEXT NOT NULL,
 note TEXT NOT NULL, revision INTEGER NOT NULL, fingerprint TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_audit (
 id INTEGER PRIMARY KEY, event_id TEXT NOT NULL REFERENCES radar_events(id),
 old_state TEXT NOT NULL, new_state TEXT NOT NULL, note TEXT NOT NULL,
 revision INTEGER NOT NULL, fingerprint TEXT NOT NULL, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_runs (
 name TEXT PRIMARY KEY, at TEXT NOT NULL, windows INTEGER NOT NULL, events INTEGER NOT NULL
);
"""


class ReviewConflict(ValueError):
    pass


def init_store(connection):
    connection.executescript(SCHEMA)


def meets_floor(row):
    """Statistical outliers on tiny windows are noise; require minimum economic size."""
    return (row.get("value") or 0) >= MIN_WINDOW_VALUE and abs(row.get("net") or 0) >= MIN_EVENT_NET


def is_event(row):
    if row.get("strong"):
        return True
    return bool((row.get("rule") or (row.get("ai") or 0) >= AI_CUTOFF) and meets_floor(row))


def event_id(source, row):
    key = "|".join([VERSION, source] + [row[k] for k in ("day", "board", "symbol", "slot")])
    return sha256(key.encode()).hexdigest()[:32]


def build_events(history, day, source, exclude_noise=False, max_signal=MAX_SIGNAL_EVENTS):
    controls = defaultdict(list)
    for row in history:
        if row["day"] < day and row.get("rule") is False and not is_event(row):
            if not exclude_noise or not (row.get("etf") or row.get("deal")):
                controls[row["board"], row["symbol"], row["slot"]].append(row)
    events = []
    for row in history:
        if row["day"] != day or not is_event(row):
            continue
        if exclude_noise and (row.get("etf") or row.get("deal")):
            continue
        triggers = [key for key in ("rule", "strong") if row.get(key)]
        if (row.get("ai") or 0) >= AI_CUTOFF:
            triggers.append("ai")
        outcomes = {}
        for horizon in ("15m", "close", "t3"):
            reference = []
            for prior in controls[row["board"], row["symbol"], row["slot"]]:
                # T+3 of a preceding event may still be in the future at detection time.
                available = prior.get("return_as_of", {}).get(horizon)
                value = prior.get("returns", {}).get(horizon)
                if value is not None and available and available[:10] < day:
                    reference.append(value)
            value = row.get("returns", {}).get(horizon)
            baseline = mean(reference) if reference else None
            outcomes[horizon] = {"value": value, "control": baseline, "n": len(reference),
                "excess": value - baseline if value is not None and baseline is not None else None,
                "as_of": row.get("return_as_of", {}).get(horizon)}
        evidence = {key: row.get(key) for key in (
            "buy", "sell", "net", "value", "ratio", "price", "price_return", "history", "low", "high",
            "relative_value", "ai", "severity", "reaction", "streak", "observed", "segment", "etf", "deal")}
        event = {"id": event_id(source, row), "version": VERSION, "source": source,
            **{key: row[key] for key in ("day", "board", "symbol", "slot")},
            "triggers": triggers, "evidence": evidence, "outcomes": outcomes}
        # Results mature later; only changes to detection evidence invalidate a review.
        event["fingerprint"] = sha256(json.dumps({"evidence": evidence, "triggers": triggers},
            sort_keys=True, allow_nan=False).encode()).hexdigest()
        events.append(event)
    if max_signal is not None:
        # Strong events are never dropped; the remaining slots go to the most extreme windows.
        strong = [e for e in events if "strong" in e["triggers"]]
        rest = sorted((e for e in events if "strong" not in e["triggers"]),
                      key=lambda e: (-(e["evidence"].get("severity") or 0),
                                     -abs(e["evidence"]["net"]), e["slot"], e["symbol"]))
        events = strong + rest[:max_signal]
    return sorted(events, key=lambda e: (-int("strong" in e["triggers"]),
        -abs(e["evidence"]["ratio"]), e["slot"], e["symbol"]))


def persist_events(connection, events):
    now = datetime.now(VN).isoformat()
    connection.executemany("""INSERT INTO radar_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET fingerprint=excluded.fingerprint, evidence=excluded.evidence,
        updated_at=excluded.updated_at WHERE radar_events.fingerprint <> excluded.fingerprint""",
        ((e["id"], e["source"], e["day"], e["board"], e["symbol"], e["slot"], e["fingerprint"],
          json.dumps(e["evidence"], ensure_ascii=False, allow_nan=False), now) for e in events))
    connection.executemany("INSERT OR IGNORE INTO event_evidence_versions VALUES (?, ?, ?, ?)",
        ((e["id"], e["fingerprint"], json.dumps(e["evidence"], ensure_ascii=False, allow_nan=False), now) for e in events))
    reviews = {r["event_id"]: dict(r) for r in connection.execute("SELECT * FROM event_reviews")}
    for event in events:
        saved = reviews.get(event["id"])
        event["review"] = {"state": saved["state"] if saved else "new",
            "note": saved["note"] if saved else "", "revision": saved["revision"] if saved else 0,
            "updated_at": saved["updated_at"] if saved else None,
            "evidence_changed": bool(saved and saved["fingerprint"] != event["fingerprint"])}


def review_event(connection, identity, state, note, revision, fingerprint):
    if state not in STATES or not isinstance(note, str) or len(note) > 1000:
        raise ValueError("Trạng thái hoặc ghi chú không hợp lệ (tối đa 1.000 ký tự).")
    if type(revision) is not int or revision < 0:
        raise ValueError("Phiên bản rà soát không hợp lệ.")
    if state in {"verified", "dismissed"} and not note.strip():
        raise ValueError("Cần ghi lý do khi xác nhận hoặc loại sự kiện.")
    connection.execute("BEGIN IMMEDIATE")
    event = connection.execute("SELECT * FROM radar_events WHERE id = ?", (identity,)).fetchone()
    if not event:
        raise LookupError("Không tìm thấy sự kiện đã phát hiện.")
    prior = connection.execute("SELECT * FROM event_reviews WHERE event_id = ?", (identity,)).fetchone()
    if revision != (prior["revision"] if prior else 0) or fingerprint != event["fingerprint"]:
        raise ReviewConflict("Sự kiện đã thay đổi. Tải lại hồ sơ trước khi lưu.")
    old_state = prior["state"] if prior else "new"
    if state in {"verified", "dismissed"} and old_state not in {"reviewing", state}:
        raise ValueError("Chuyển sang Đang rà soát trước khi kết luận.")
    now = datetime.now(VN).isoformat()
    connection.execute("INSERT OR REPLACE INTO event_reviews VALUES (?, ?, ?, ?, ?, ?)",
        (identity, state, note.strip(), revision + 1, fingerprint, now))
    connection.execute("""INSERT INTO event_audit
        (event_id, old_state, new_state, note, revision, fingerprint, at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (identity, old_state, state, note.strip(), revision + 1, fingerprint, now))
    return {"state": state, "note": note.strip(), "revision": revision + 1,
            "updated_at": now, "evidence_changed": False}


def audit_for(connection, identity):
    return [dict(row) for row in connection.execute("""SELECT old_state, new_state, note, revision, at
        FROM event_audit WHERE event_id = ? ORDER BY id DESC LIMIT 30""", (identity,))]


def ssi_history(now=None, store=None, only_day=None):
    """Annotated, scored and enriched SSI windows (``only_day=None`` scores every session)."""
    from analysis_tools import context_data, enrich
    from models import score_sessions
    from radar import annotate, database, flow_windows, stored_snapshots
    store = store or database
    now = now or datetime.now(VN)
    try:
        context = context_data()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        context = {"etf": [], "holdings": []}
    with store() as connection:
        snapshots = stored_snapshots(connection)
    rows = annotate(flow_windows(snapshots, as_of=now))
    score_sessions(rows, only_day=only_day)
    with store() as connection:
        enrich(connection, rows, context)
    return rows


def process_ssi_events(now=None, store=None):
    """Collector-side detection: persists events even when no dashboard is open."""
    from radar import database
    store = store or database
    now = now or datetime.now(VN)
    day = now.date().isoformat()
    rows = ssi_history(now, store, only_day=day)
    events = build_events(rows, day, "ssi")
    with store() as connection:
        init_store(connection)
        persist_events(connection, events)
        connection.execute("INSERT OR REPLACE INTO workflow_runs VALUES ('events', ?, ?, ?)",
            (now.isoformat(), sum(r["day"] == day for r in rows), len(events)))
    return len(events)
