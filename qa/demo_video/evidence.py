"""Real evidence for the "SSI API -> store" scene: one live SSI REST call and the stored data counts.

It runs check_ssi.py (read-only REST: authentication, securitiesByBoard, securitiesSummary; about three requests)
and reads the local database. No key or token is returned; results are cached so rebuilding the video does not call
SSI again unless refreshed.
"""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "deliverables" / "demo-evidence.json"
COMMAND = ["python", "check_ssi.py", "HPG", "2026-11-25", "2026-11-27"]


def collect(refresh=False):
    if CACHE.is_file() and not refresh:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    result = subprocess.run([sys.executable] + COMMAND[1:], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=180, stdin=subprocess.DEVNULL)
    output = result.stdout.decode("utf-8", "replace").strip()
    csv_path = ROOT / "data" / "ssi-HPG.csv"
    rows = csv_path.read_text(encoding="utf-8-sig").splitlines() if result.returncode == 0 and csv_path.is_file() else []
    db = sqlite3.connect((ROOT / "data" / "radar-ssi.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)
    counts = []
    for label, sql in (("securities (cổ phiếu trong danh mục)", "SELECT COUNT(*) FROM securities WHERE stock_type='Stock'"),
                       ("daily_summaries (bản ghi cuối ngày)", "SELECT COUNT(*) FROM daily_summaries"),
                       ("daily_summaries (số phiên)", "SELECT COUNT(DISTINCT day) FROM daily_summaries"),
                       ("index_daily (bản ghi chỉ số)", "SELECT COUNT(*) FROM index_daily"),
                       ("snapshots (nội phiên 15 phút)", "SELECT COUNT(*) FROM snapshots"),
                       ("market_samples (nội phiên 1 phút)", "SELECT COUNT(*) FROM market_samples")):
        counts.append((label, db.execute(sql).fetchone()[0]))
    db.close()
    evidence = {"command": " ".join(COMMAND), "exit": result.returncode, "output": output, "csv": rows, "counts": counts}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    return evidence


if __name__ == "__main__":
    data = collect(refresh="--refresh" in sys.argv)
    print(data["command"], "->", data["output"], "|", len(data["csv"]), "csv lines")
