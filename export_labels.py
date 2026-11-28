"""Export reviewed events as a labelled dataset (verified = 1, dismissed = 0).

    python export_labels.py [--out data/labels.csv] [--all-states]

Labels are the reviewer's judgement of the *evidence*, not a profit outcome. Rows whose
evidence changed after the review are marked ``stale`` and should be excluded when training.
"""
import argparse
import csv
import json
from pathlib import Path

from events import init_store
from radar import ROOT, console_utf8, database

EVIDENCE = ("ratio", "net", "value", "price_return", "relative_value", "ai", "severity", "streak",
            "history", "low", "high")
COLUMNS = ["event_id", "source", "day", "board", "symbol", "slot", "state", "label", "stale", "revision",
           "note", "reviewed_at"] + list(EVIDENCE)


def rows(connection, all_states=False):
    query = """SELECT e.id, e.source, e.day, e.board, e.symbol, e.slot, e.evidence, e.fingerprint,
        r.state, r.note, r.revision, r.fingerprint AS reviewed_fingerprint, r.updated_at
        FROM event_reviews r JOIN radar_events e ON e.id = r.event_id
        ORDER BY e.day, e.slot, e.symbol"""
    for row in connection.execute(query):
        if not all_states and row["state"] not in {"verified", "dismissed"}:
            continue
        evidence = json.loads(row["evidence"])
        yield {"event_id": row["id"], "source": row["source"], "day": row["day"], "board": row["board"],
               "symbol": row["symbol"], "slot": row["slot"], "state": row["state"],
               "label": {"verified": 1, "dismissed": 0}.get(row["state"], ""),
               "stale": int(row["reviewed_fingerprint"] != row["fingerprint"]),
               "revision": row["revision"], "note": row["note"], "reviewed_at": row["updated_at"],
               **{key: evidence.get(key) for key in EVIDENCE}}


def write(path, records):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, COLUMNS)
        writer.writeheader()
        for record in records:
            writer.writerow(record)
            count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(ROOT / "data" / "labels.csv"))
    parser.add_argument("--all-states", action="store_true", help="gồm cả mới/đang rà soát")
    args = parser.parse_args()
    console_utf8()
    with database() as connection:
        init_store(connection)
        count = write(args.out, rows(connection, args.all_states))
    print("Đã ghi {} dòng vào {}".format(count, args.out))


if __name__ == "__main__":
    main()
