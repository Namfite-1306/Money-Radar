"""Frozen evidence and price-reaction evaluation for market-wide pressure alerts.

python market_events.py --rebuild --json data/market-evaluation.json
Only stored SSI observations are used. No network calls or Telegram dispatch.
"""
import argparse
from datetime import datetime, timedelta
from hashlib import sha256
import json
from math import isfinite
from statistics import mean

from evaluation import summarize
from market_history import archive, apply_baselines
from market_monitor import VERSION, preferences, stored_windows, urgent
from radar import BLOCKS, CLOSE, VN, database
from trading_calendar import load, nth_after

HORIZONS = ("15m", "close", "t3")


def positive(value):
    try:
        value = float(value)
        return value if isfinite(value) and value > 0 else None
    except (TypeError, ValueError):
        return None


def persist(db, rows, prefs, now, source="ssi"):
    """One frozen event per qualifying window and threshold definition, regardless of sending."""
    if source not in {"ssi", "synthetic"}:
        raise ValueError("Invalid event source")
    thresholds = {k: prefs[k] for k in ("min_net", "min_ratio", "min_coverage")}
    count = 0
    for row in rows:
        if not urgent(row, prefs):
            continue
        end = datetime.fromisoformat(row["day"]+"T"+row["slot"]).replace(tzinfo=VN)
        if end > now:
            continue
        identity_parts = [row["day"], row["board"], row["symbol"], row["slot"], VERSION, thresholds]
        if source != "ssi": identity_parts.insert(0, source)
        identity = json.dumps(identity_parts, sort_keys=True)
        identity = sha256(identity.encode()).hexdigest()
        evidence = {"source": source, "window": row, "thresholds": thresholds,
            "preference_revision": prefs["revision"], "watched": row["symbol"] in prefs["symbols"]}
        count += db.execute("INSERT OR IGNORE INTO market_events (id,day,board,symbol,slot,version,detected_at,retrospective,evidence,source) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (identity, row["day"], row["board"], row["symbol"], row["slot"], VERSION,
             now.isoformat(), int((now-end).total_seconds() > 300), json.dumps(evidence, sort_keys=True), source)).rowcount
    return count


def outcome(db, row, horizon, now, calendar, version=VERSION):
    day, board, symbol = (row[k] for k in ("day", "board", "symbol"))
    end = datetime.fromisoformat(day+"T"+row["slot"]).replace(tzinfo=VN)
    if horizon == "t3":
        target_day, unknown = nth_after(calendar, board, day)
        if unknown:
            return {"status": "pending" if unknown > now.date().isoformat() else "calendar_unknown",
                    "target_at": None, "price": None, "value": None}
    else:
        target_day = day
    target = (end+timedelta(minutes=15) if horizon == "15m" else
              datetime.combine(datetime.fromisoformat(target_day).date(), CLOSE[board], VN))
    result = dict(status="pending", target_at=target.isoformat(), price=None, value=None)
    if target > now:
        return result
    conflict = db.execute("SELECT 1 FROM market_quality WHERE board=? AND symbol=? AND day>=? AND day<=? "
        "AND kind='close_conflict' LIMIT 1", (board, symbol, day, target_day)).fetchone()
    if conflict and horizon != "15m":
        result["status"] = "price_conflict"
        return result
    if horizon == "15m" and not any(opening <= target.time() <= closing for opening, closing in BLOCKS[board]) and target.time() != CLOSE[board]:
        result["status"] = "not_applicable"
        return result
    price = None
    if horizon != "15m" or target.time() == CLOSE[board]:
        raw = db.execute("SELECT payload FROM daily_summaries WHERE day=? AND board=? AND symbol=?",
                         (target.date().isoformat(), board, symbol)).fetchone()
        price = positive(json.loads(raw[0]).get("close")) if raw else None
    else:
        saved = db.execute("SELECT payload FROM market_windows WHERE day=? AND board=? AND symbol=? AND slot=? AND version=?",
            (day, board, symbol, target.strftime("%H:%M"), version)).fetchone()
        if saved:
            saved = json.loads(saved[0])
            observed = datetime.fromisoformat(saved["observed"])
            if timedelta(0) <= target-observed <= timedelta(seconds=90):
                price = positive(saved["price"])
        if price is None:
            sample = db.execute("SELECT at,price FROM market_samples WHERE board=? AND symbol=? AND cutoff>=? "
                "AND cutoff<=? ORDER BY cutoff DESC LIMIT 1",
                (board, symbol, (target-timedelta(seconds=90)).isoformat(), target.isoformat())).fetchone()
            if sample and timedelta(0) <= target-datetime.fromisoformat(sample["at"]) <= timedelta(seconds=90):
                price = positive(sample["price"])
    base = positive(row["price"])
    result.update(status="ready" if price and base else "missing_price", price=price,
                  value=price/base-1 if price and base else None)
    return result


def evaluate(db, now=None, limit=500, force=False):
    now = now or datetime.now(VN)
    calendar = load(db)
    records = db.execute("""SELECT e.* FROM market_events e LEFT JOIN market_outcomes o ON o.event_id=e.id
        GROUP BY e.id HAVING ? OR COUNT(o.horizon)<3 OR SUM(o.status NOT IN ('ready','not_applicable'))>0
        ORDER BY MIN(o.evaluated_at),e.day,e.slot LIMIT ?""", (force, limit)).fetchall()
    for index, event in enumerate(records):
        evidence = json.loads(event["evidence"]); row = evidence["window"]
        direction = 1 if row["pressure"] > 0 else -1
        # Same symbol/slot, preceding dates. Control outcomes must already be known at signal time.
        candidates = db.execute("SELECT payload FROM market_windows WHERE board=? AND symbol=? AND slot=? "
            "AND day<? AND version=? ORDER BY day DESC LIMIT 60",
            (event["board"], event["symbol"], event["slot"], event["day"], event["version"])).fetchall()
        detection = datetime.fromisoformat(event["day"]+"T"+event["slot"]).replace(tzinfo=VN)
        for horizon in HORIZONS:
            previous = db.execute("SELECT * FROM market_outcomes WHERE event_id=? AND horizon=?",
                                  (event["id"], horizon)).fetchone()
            if previous and previous["status"] in {"ready", "not_applicable"} and not force:
                continue
            result = outcome(db, row, horizon, now, calendar, event["version"])
            controls = []
            if result["status"] == "ready":
                for candidate in candidates:
                    candidate = json.loads(candidate[0])
                    if candidate["coverage"] < evidence["thresholds"]["min_coverage"] or urgent(candidate, evidence["thresholds"]):
                        continue
                    control = outcome(db, candidate, horizon, detection, calendar, event["version"])
                    if control["status"] == "ready":
                        controls.append(control["value"])
            control_return = mean(controls) if controls else None
            changed = previous and any(previous[k] != v for k,v in {
                "status":result["status"], "target_at":result["target_at"], "price":result["price"],
                "raw_return":result["value"], "control_return":control_return, "controls":len(controls)}.items())
            if previous and (force or changed):
                db.execute("INSERT INTO market_outcome_audit(event_id,horizon,previous_value,changed_at) VALUES (?,?,?,?)",
                    (event["id"], horizon, json.dumps(dict(previous)), now.isoformat()))
            db.execute("INSERT OR REPLACE INTO market_outcomes VALUES (?,?,?,?,?,?,?,?,?,?)",
                (event["id"], horizon, result["status"], result["target_at"], result["price"], result["value"],
                 direction*result["value"] if result["value"] is not None else None,
                 control_return, len(controls), now.isoformat()))
        if (index+1) % 50 == 0:
            db.commit()  # yield the SQLite write lock between research batches
    return len(records)


def episodes(events):
    """Group overlapping same-direction windows; first detection is the representative.

    Threshold/version/source changes and direction reversals start a new episode.
    Membership is derived from immutable evidence, never a hindsight peak.
    """
    groups, active = [], {}
    for event in sorted(events, key=lambda e: (e["day"], e["slot"], e["id"])):
        evidence = json.loads(event["evidence"])
        side = 1 if evidence["window"]["pressure"] > 0 else -1
        key = (event["day"], event["board"], event["symbol"], event["source"], event["version"],
               json.dumps(evidence["thresholds"], sort_keys=True))
        at = datetime.fromisoformat(event["day"]+"T"+event["slot"])
        prior = active.get(key)
        if not prior or prior["direction"] != side or at-prior["last_at"] > timedelta(minutes=5):
            prior = dict(id=event["id"], symbol=event["symbol"], board=event["board"], day=event["day"],
                         start=event["slot"], end=event["slot"], direction=side, members=[], last_at=at)
            groups.append(prior)
            active[key] = prior
        prior["members"].append(event)
        prior.update(end=event["slot"], last_at=at)
    return groups


def dossier(db, identity, source="ssi"):
    event = db.execute("SELECT * FROM market_events WHERE id=? AND source=?", (identity, source)).fetchone()
    if not event:
        return None
    candidates = db.execute("SELECT * FROM market_events WHERE day=? AND board=? AND symbol=? AND source=?",
        (event["day"], event["board"], event["symbol"], source)).fetchall()
    group = next(g for g in episodes(candidates) if any(e["id"] == identity for e in g["members"]))
    first = group["members"][0]
    result = {k: v for k, v in group.items() if k not in {"members", "last_at"}}
    result.update(source=source, version=first["version"], windows=len(group["members"]), representative=first["id"],
        evidence=json.loads(first["evidence"]), detected_at=first["detected_at"],
        retrospective=bool(first["retrospective"]),
        outcomes=[dict(r) for r in db.execute("SELECT * FROM market_outcomes WHERE event_id=?", (first["id"],))],
        quality=[dict(r) for r in db.execute("SELECT day,kind,detail FROM market_quality WHERE board=? AND symbol=? AND day>=? ORDER BY day LIMIT 30",
                    (first["board"], first["symbol"], first["day"]))],
        revisions=db.execute("SELECT COUNT(*) FROM market_outcome_audit WHERE event_id=?", (first["id"],)).fetchone()[0])
    return result


def summary(db, day=None, board=None, symbol=None, source="ssi", scope="ALL", members=None, unit="episode"):
    events = db.execute("SELECT * FROM market_events WHERE (? IS NULL OR day=?) AND (? IS NULL OR board=?) "
                        "AND (? IS NULL OR symbol=?) AND source=?", (day, day, board, board, symbol, symbol, source)).fetchall()
    from market_store import in_scope
    events = [e for e in events if in_scope(e, scope, members)]
    groups = episodes(events)
    windows = len(events)
    notifications = 0
    if source == "ssi":
        sent = {tuple(r) for r in db.execute("SELECT day,board,symbol,slot,version FROM market_notifications")}
        notifications = len({(e["day"],e["board"],e["symbol"],e["slot"],e["version"]) for e in events} & sent)
    if unit == "episode":
        events = [g["members"][0] for g in groups]
    result = {"version": VERSION, "source": source, "day": day, "board": board, "symbol": symbol,
        "events": len(events), "windows": windows, "episodes": len(groups), "notifications": notifications, "unit": unit,
        "recent": [],
        "retrospective": sum(e["retrospective"] for e in events),
        "horizons": {}, "note": "Mỗi đợt dùng cửa sổ đầu tiên; ngắt khi đổi chiều hoặc cách quá 5 phút. Giá chưa điều chỉnh, chưa trừ phí; T+3 có thể bị ảnh hưởng bởi quyền cổ đông chưa xác minh. Không phải lợi nhuận chiến lược."}
    result["recent"] = [dict(id=g["id"],day=g["day"],board=g["board"],symbol=g["symbol"],start=g["start"],
        end=g["end"],direction=g["direction"],windows=len(g["members"])) for g in reversed(groups[-30:])]
    if unit == "window":
        result["note"] = "Mẫu là từng cửa sổ, có chồng lấn và không độc lập. " + result["note"]
    for horizon in HORIZONS:
        raw, excess, statuses = [], [], {}
        for event in events:
            row = db.execute("SELECT * FROM market_outcomes WHERE event_id=? AND horizon=?", (event["id"], horizon)).fetchone()
            status = row["status"] if row else "unevaluated"
            statuses[status] = statuses.get(status, 0)+1
            if row and row["status"] == "ready" and row["directed_return"] is not None:
                raw.append((event["day"], row["directed_return"]))
                if row["control_return"] is not None:
                    direction = 1 if json.loads(event["evidence"])["window"]["pressure"] > 0 else -1
                    excess.append((event["day"], direction*(row["raw_return"]-row["control_return"])))
        result["horizons"][horizon] = {"raw": summarize(raw), "excess": summarize(excess), "statuses": statuses}
    return result


def process(now=None, store=None, rebuild=False, source="ssi"):
    now = now or datetime.now(VN)
    with (store or database)() as db:
        archive(db, now, rebuild)
        db.commit()
        prefs = preferences(db)
        if rebuild:
            rows = [json.loads(r[0]) for r in db.execute("SELECT payload FROM market_windows WHERE version=? AND day<=? ORDER BY day,slot",
                                                       (VERSION, now.date().isoformat()))]
            rows = apply_baselines(db, rows)
        else:
            rows = stored_windows(db, now, now.date().isoformat())
        added = persist(db, rows, prefs, now, source)
        db.commit()
        evaluated = evaluate(db, now)
        db.execute("CREATE TABLE IF NOT EXISTS workflow_runs (name TEXT PRIMARY KEY,at TEXT,windows INTEGER,events INTEGER)")
        db.execute("INSERT OR REPLACE INTO workflow_runs VALUES ('market_events',?,?,?)", (now.isoformat(), len(rows), added))
    return {"new_events": added, "evaluated": evaluated}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true", help="Archive all retained samples; late events are marked retrospective.")
    parser.add_argument("--json", help="Write evaluation report.")
    parser.add_argument("--reevaluate", action="store_true", help="Recompute all outcomes from stored data; keep previous values in audit.")
    args = parser.parse_args()
    print(process(rebuild=args.rebuild))
    with database() as connection:
        if args.reevaluate:
            evaluate(connection, limit=1000000, force=True)
        result = summary(connection)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=True, indent=2))
