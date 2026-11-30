"""Session evidence: absent SSI data is unknown, never an inferred exchange holiday."""
from datetime import date, datetime, timedelta
import json
from urllib.parse import urlsplit

from market_store import BENCHMARKS


def load(db):
    result = {}
    for board, day, status in db.execute("SELECT board,day,status FROM trading_sessions"):
        result[board, day] = status
    observed = set()
    for board, index in BENCHMARKS.items():
        observed.update((board, r[0]) for r in db.execute("SELECT day FROM index_daily WHERE code=?", (index,)))
    for table, field in [("daily_summaries", "day"), ("session_observations", "day")]:
        observed.update(tuple(r) for r in db.execute("SELECT DISTINCT board,substr("+field+",1,10) FROM "+table))
    for key in observed:
        result[key] = "conflict" if result.get(key) == "closed" else "open"
    return result


def nth_after(calendar, board, day, count=3):
    current = date.fromisoformat(day)
    for _ in range(370):
        current += timedelta(days=1)
        key = board, current.isoformat()
        status = calendar.get(key, "closed" if current.weekday() >= 5 else "unknown")
        if status not in {"open", "closed"}:
            return None, current.isoformat()
        if status == "open":
            count -= 1
            if count == 0:
                return current.isoformat(), None
    return None, current.isoformat()


def validate(entries):
    """Operator-supplied SSI citations; the URL itself is not proof the content was verified."""
    if not isinstance(entries, list) or not 1 <= len(entries) <= 1000:
        raise ValueError("Cần danh sách từ 1 đến 1000 phiên.")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"board", "day", "status", "source"}:
            raise ValueError("Mỗi phiên cần board, day, status, source.")
        if entry["board"] not in BENCHMARKS or entry["status"] not in {"open", "closed"}:
            raise ValueError("Sàn hoặc trạng thái không hợp lệ.")
        if not isinstance(entry["day"], str) or date.fromisoformat(entry["day"]).isoformat() != entry["day"]:
            raise ValueError("Ngày cần định dạng YYYY-MM-DD.")
        if not isinstance(entry["source"], str) or len(entry["source"]) > 1500:
            raise ValueError("Cần đường dẫn nguồn SSI.")
        url = urlsplit(entry["source"])
        host = (url.hostname or "").lower()
        if url.scheme != "https" or not (host == "ssi.com.vn" or host.endswith(".ssi.com.vn")) or url.username or url.password:
            raise ValueError("Nguồn phải là URL HTTPS thuộc SSI.")
        key = entry["board"], entry["day"]
        if key in seen: raise ValueError("Một sàn/ngày chỉ được xuất hiện một lần.")
        seen.add(key)
    return entries


def apply(db, entries, replace=False, now=None):
    from radar import VN
    entries = validate(entries)
    now = now or datetime.now(VN)
    changes = []
    for entry in entries:
        board, day = entry["board"], entry["day"]
        old = db.execute("SELECT status,source FROM trading_sessions WHERE board=? AND day=?", (board, day)).fetchone()
        if old and tuple(old) == (entry["status"], entry["source"]): continue
        if old and not replace: raise ValueError("Phiên đã có lịch. Cần --replace để sửa và lưu nhật ký.")
        observed = (db.execute("SELECT 1 FROM session_observations WHERE board=? AND day=?", (board, day)).fetchone()
            or db.execute("SELECT 1 FROM daily_summaries WHERE board=? AND day=? LIMIT 1", (board, day)).fetchone()
            or db.execute("SELECT 1 FROM index_daily WHERE code=? AND day=?", (BENCHMARKS[board], day)).fetchone())
        if observed and entry["status"] == "closed":
            raise ValueError("SSI đã có giao dịch/phiên quan sát được. Cần rà soát nguồn thay vì đánh dấu nghỉ.")
        changes.append((entry, list(old) if old else None))
    for entry, old in changes:
        board, day = entry["board"], entry["day"]
        db.execute("INSERT OR REPLACE INTO trading_sessions VALUES (?,?,?,?)", (board, day, entry["status"], entry["source"]))
        db.execute("INSERT INTO trading_session_audit(board,day,old_value,new_value,changed_at) VALUES (?,?,?,?,?)",
                   (board, day, json.dumps(old), json.dumps(entry), now.isoformat()))
        outcomes = db.execute("SELECT o.* FROM market_outcomes o JOIN market_events e ON e.id=o.event_id "
            "WHERE e.board=? AND e.day<? AND o.horizon='t3' AND (o.target_at>=? OR o.target_at IS NULL)", (board, day, day)).fetchall()
        for outcome in outcomes:
            if outcome["status"] == "ready":
                db.execute("INSERT INTO market_outcome_audit(event_id,horizon,previous_value,changed_at) VALUES (?,?,?,?)",
                    (outcome["event_id"], "t3", json.dumps(dict(outcome)), now.isoformat()))
            db.execute("UPDATE market_outcomes SET status='calendar_changed' WHERE event_id=? AND horizon='t3'", (outcome["event_id"],))
    return len(changes)


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from radar import DB, console_utf8, database
    parser = argparse.ArgumentParser(description="Nhập lịch phiên có dẫn nguồn SSI. Mặc định chỉ xem, không ghi.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--database", type=Path, default=DB)
    args = parser.parse_args(); console_utf8()
    try:
        entries = validate(json.loads(args.file.read_text(encoding="utf-8-sig")))
        if args.apply:
            with database(args.database) as connection: changed = apply(connection, entries, args.replace)
            print("Đã lưu {} thay đổi; T+3 bị ảnh hưởng sẽ được đánh giá lại.".format(changed))
        else:
            print(json.dumps({"preview_only": True, "sessions": entries,
                "note": "Người nhập cần đọc và xác nhận nội dung nguồn; chương trình chỉ kiểm tra định dạng URL SSI."}, ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError) as error:
        raise SystemExit("Không nhập lịch ({}).".format(type(error).__name__)) from None
