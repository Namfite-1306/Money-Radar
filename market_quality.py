"""Import reconciliation flags from an existing SSI trial report; no network access.

python market_quality.py data/trials/2026-11-20_2026-11-27/report.json --apply
Values from different SSI endpoints are preserved, never silently reconciled.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path

from radar import VN, database


def apply(db, report, now=None):
    now = now or datetime.now(VN)
    count = 0
    for record in report.get("candle_reconciliation", []):
        stock = db.execute("SELECT board FROM securities WHERE symbol=?", (record["symbol"],)).fetchone()
        if not stock:
            continue
        for field in ("close", "value", "volume"):
            comparison = record.get(field, {})
            if comparison.get("matches") is not False:
                continue
            kind = "close_conflict" if field == "close" else field+"_definition"
            db.execute("INSERT OR REPLACE INTO market_quality VALUES (?,?,?,?,?,?)",
                (record["day"], stock[0], record["symbol"], kind, json.dumps(comparison), now.isoformat()))
            count += 1
        if record.get("close", {}).get("matches") is False:
            # A newly discovered conflict also invalidates previously ready outcomes, preserving audit.
            outcomes = db.execute("SELECT o.* FROM market_outcomes o JOIN market_events e ON e.id=o.event_id "
                "WHERE e.board=? AND e.symbol=? AND e.day<=? AND o.target_at>=? "
                "AND o.horizon IN ('close','t3') AND o.status='ready'",
                (stock[0], record["symbol"], record["day"], record["day"])).fetchall()
            for row in outcomes:
                db.execute("INSERT INTO market_outcome_audit(event_id,horizon,previous_value,changed_at) VALUES (?,?,?,?)",
                    (row["event_id"], row["horizon"], json.dumps(dict(row)), now.isoformat()))
                db.execute("UPDATE market_outcomes SET status='price_conflict',price=NULL,raw_return=NULL,"
                    "directed_return=NULL,control_return=NULL,controls=0 WHERE event_id=? AND horizon=?",
                    (row["event_id"], row["horizon"]))
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    if args.apply:
        with database() as db:
            print("Stored quality flags:", apply(db, report))
    else:
        print(json.dumps(report.get("candle_reconciliation", []), ensure_ascii=True))
