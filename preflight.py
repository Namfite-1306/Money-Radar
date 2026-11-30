"""Offline readiness checks. No authentication, WebSocket, or Telegram requests.

python preflight.py --mode demo
python preflight.py --mode live --json data/preflight.json
Configuration readiness is separate from verified live connectivity.
"""
import argparse
from contextlib import closing
from datetime import datetime, time
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from tempfile import TemporaryFile

from radar import DB, ROOT, VN, console_utf8
from health import market_open


def configuration(root, environ=None):
    values = {}
    path = root/".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key.strip()):
                values[key.strip().upper()] = value.strip().strip('"').strip("'")
    values.update(os.environ if environ is None else environ)
    return values


def inspect(root=ROOT, db_path=DB, mode="live", now=None, environ=None, write_probe=True):
    root, db_path = Path(root), Path(db_path)
    now = now or datetime.now(VN)
    values = configuration(root, environ)
    checks = []

    def add(name, status, detail):
        checks.append(dict(name=name, status=status, detail=detail))

    add("python", "pass" if sys.version_info >= (3,8) else "fail", "Python "+sys.version.split()[0])
    if sys.version_info < (3,11):
        add("python_support", "warn", "Nên dùng Python 3.11 trở lên; phiên bản hiện tại chỉ được kiểm tra khả năng chạy.")
    present = importlib.util.find_spec("websockets") is not None
    add("stream_library", "pass" if present or mode == "demo" else "fail",
        "Thư viện WebSocket có sẵn." if present else "Mô phỏng không cần WebSocket. Dữ liệu thật cần pip install -r requirements.txt.")
    keys = all(bool(values.get(name, "").strip()) for name in ["SSI_API_KEY", "SSI_API_SECRET"])
    add("ssi_configuration", "pass" if keys else ("info" if mode == "demo" else "fail"),
        "Có cấu hình khóa SSI; chưa xác thực qua mạng." if keys else "Chưa có SSI_API_KEY/SSI_API_SECRET. Mô phỏng vẫn chạy được.")
    data_dir = db_path.parent
    if write_probe:
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryFile(dir=str(data_dir)) as handle:
                handle.write(b"radar-preflight"); handle.flush()
            add("storage_write", "pass", "Tạo và ghi tệp thử thành công; tệp thử đã được dọn.")
        except OSError:
            add("storage_write", "fail", "Không ghi được thư mục dữ liệu. Kiểm tra quyền ghi và dung lượng.")
    else:
        add("storage_write", "info", "API chỉ đọc; dùng python preflight.py để thử quyền ghi thực tế.")
    try:
        free = shutil.disk_usage(data_dir if data_dir.exists() else root).free/1024**3
        add("disk_space", "pass" if free >= 1 else "warn", "Dung lượng trống {:.1f} GB; cần theo dõi khi thu toàn thị trường.".format(free))
    except OSError:
        add("disk_space", "warn", "Không đọc được dung lượng ổ đĩa.")
    operational = ("outside_hours" if not market_open(now) else
                   "lunch_break" if time(11,30) < now.time() < time(13) else "waiting")
    prefs_enabled = False; watch_count = 0; last_sample = None; feed = None; catalog = 0
    if not db_path.is_file():
        add("database", "info" if mode == "demo" else "warn", "Chưa có database SSI. Dashboard có mô phỏng tích hợp sẵn.")
    else:
        try:
            with closing(sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("integrity")
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                add("database", "pass", "SQLite đọc được và kiểm tra toàn vẹn đạt.")
                if "securities" in tables:
                    catalog = db.execute("SELECT count(*) FROM securities WHERE stock_type='Stock' AND as_of="
                        "(SELECT as_of FROM market_sync WHERE name='catalog')").fetchone()[0] if "market_sync" in tables else 0
                if "monitor_preferences" in tables:
                    row = db.execute("SELECT enabled,symbols FROM monitor_preferences WHERE id=1").fetchone()
                    if row: prefs_enabled, watch_count = bool(row[0]), len(json.loads(row[1]))
                if "feed" in tables:
                    row = db.execute("SELECT state,at FROM feed WHERE id=1").fetchone()
                    if row:
                        feed = {"state": row[0], "at": row[1]}
                        if operational not in {"outside_hours", "lunch_break"}:
                            elapsed = (now-datetime.fromisoformat(row[1])).total_seconds()
                            operational = "clock_error" if elapsed < -5 else row[0] if elapsed <= 120 else "stale"
                if "market_samples" in tables:
                    last_sample = db.execute("SELECT MAX(at) FROM market_samples").fetchone()[0]
                required = {"market_windows", "market_events", "market_outcomes", "trading_sessions", "session_observations", "trading_session_audit", "market_outcome_audit"}
                add("schema", "pass" if required <= tables else "warn", "Có schema nghiên cứu mới." if required <= tables else "Khởi động dashboard để nâng cấp schema tự động.")
        except (sqlite3.Error, ValueError, TypeError):
            add("database", "fail", "Không đọc được dữ liệu hoặc cấu trúc database. Sao lưu trước khi xử lý.")
    add("catalog", "pass" if catalog else "info", "{} cổ phiếu đã lưu; con số này không bảo đảm đủ dữ liệu nội ngày.".format(catalog))
    token, chat = (values.get(k, "").strip() for k in ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"])
    telegram = bool(re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) and re.fullmatch(r"-?[0-9]+|@[A-Za-z0-9_]+", chat))
    add("watchlist", "pass" if prefs_enabled and watch_count else "warn", "Đã bật {} mã.".format(watch_count) if prefs_enabled and watch_count else "Chưa bật danh mục cảnh báo; mở Theo dõi cổ phiếu để lưu và bật.")
    add("telegram", "pass" if telegram else ("fail" if prefs_enabled else "warn"),
        "Có cấu hình Telegram đúng định dạng; chưa thử gửi." if telegram else "Thiếu hoặc sai định dạng token/chat ID; chưa thể gửi thông báo.")
    failures = [c for c in checks if c["status"] == "fail"]
    return {"mode": mode, "checked_at": now.isoformat(), "checks": checks,
        "configuration_ready": not failures, "network_verified": False,
        "notifications_configured": prefs_enabled and watch_count > 0 and telegram,
        "operation": operational, "feed": feed, "last_sample": last_sample,
        "note": "Đây là kiểm tra offline. Ngoài giờ giao dịch không chứng minh kết nối hoặc chất lượng cảnh báo đã đạt."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["demo", "live"], default="live")
    parser.add_argument("--json")
    args = parser.parse_args(); console_utf8()
    result = inspect(mode=args.mode)
    if args.json:
        out = Path(args.json); out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(not result["configuration_ready"])
