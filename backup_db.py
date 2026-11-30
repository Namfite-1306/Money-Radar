"""Consistent local SQLite backup, including committed WAL data. Never overwrites a file."""
import argparse
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3

from radar import DB, ROOT, VN, console_utf8


def backup(source, target):
    source, target = Path(source).resolve(), Path(target).resolve()
    if not source.is_file() or source == target:
        raise ValueError("Cần database nguồn tồn tại và tệp đích khác nguồn.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb"): pass
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("Backup integrity check failed")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DB)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(); console_utf8()
    target = args.output or ROOT/"data"/"backups"/("radar-"+datetime.now(VN).strftime("%Y%m%d-%H%M%S-%f")+".sqlite3")
    try: print("Đã sao lưu và kiểm tra toàn vẹn:", backup(args.source, target))
    except (OSError, ValueError, sqlite3.Error) as error:
        raise SystemExit("Chưa tạo được bản sao lưu ({}); tệp đích có sẵn không bị ghi đè.".format(type(error).__name__)) from None
