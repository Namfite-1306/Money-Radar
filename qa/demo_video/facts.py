"""Facts shown in the demo video, read from the local project (read-only). Never reads or prints secret values."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def database_facts():
    db = sqlite3.connect((ROOT / "data" / "radar-ssi.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)
    q = lambda sql, *a: db.execute(sql, a).fetchall()
    facts = {
        "catalog": dict(q("SELECT board, COUNT(*) FROM securities WHERE stock_type='Stock' GROUP BY board")),
        "daily": q("SELECT day, COUNT(*) FROM daily_summaries GROUP BY day ORDER BY day"),
        "index_codes": q("SELECT COUNT(DISTINCT code) FROM index_daily")[0][0],
        "vnindex": [(d, json.loads(p).get("indexValue"), json.loads(p).get("indexChangePercentage"))
                    for d, p in q("SELECT day, payload FROM index_daily WHERE code='VNINDEX' ORDER BY day")],
        "intraday": {t: q("SELECT COUNT(*) FROM " + t)[0][0] for t in ("snapshots", "market_samples", "stream_events")},
    }
    row = q("SELECT day, buy, sell FROM daily_summaries WHERE symbol='HPG' AND buy IS NOT NULL ORDER BY day LIMIT 1")
    facts["hpg"] = row[0] if row else None
    db.close()
    log = (ROOT / "data" / "ssi-collector.log").read_text(encoding="utf-8").splitlines()
    facts["log"] = [line for line in log if "gián đoạn" in line or "chấp nhận" in line][:8]
    return facts


def tick_rule_example():
    """Run the real collector code on a small tick sequence."""
    from collect_ssi import Ticker
    VN = datetime.now().astimezone().tzinfo
    start = datetime(2026, 11, 16, 9, 15, tzinfo=VN)
    ticker, rows = Ticker(start.date()), []
    for i, price in enumerate([25000, 25050, 25050, 25000, 25000, 25100]):
        ticker.update("trade", start + timedelta(seconds=i), {"p": price, "q": 1000, "v": (i + 1) * 1000})
        rows.append((price, ticker.tick_side, ticker.buy_active, ticker.sell_active))
    return rows


def run(cmd, timeout=300):
    """Run a command with its output in a file: a pipe can stay open (and block) while a test child lingers."""
    with tempfile.TemporaryFile() as log:
        try:
            code = subprocess.run(cmd, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT, timeout=timeout,
                                  stdin=subprocess.DEVNULL).returncode
        except subprocess.TimeoutExpired:
            return 1, "timeout"
        log.seek(0)
        return code, log.read().decode("utf-8", "replace")


def test_facts():
    out = {}
    code, text = run([sys.executable, "-m", "unittest", "discover", "-p", "test_*.py"])
    match = re.search(r"Ran (\d+) tests? in ([\d.]+)s\s+(OK|FAILED[^\n]*)", text)
    out["tests"] = (int(match.group(1)), match.group(3)) if match else (None, "không đọc được")
    ruff = os.environ.get("RUFF")
    out["ruff"] = None
    if ruff and Path(ruff).is_file():
        code, text = run([ruff, "check", "."])
        out["ruff"] = text.strip().splitlines()[-1] if text.strip() else ""
    return out


def secret_scan():
    """True when none of the secret values in .env appears in any tracked file or commit (values are never printed)."""
    from radar import load_env
    load_env()
    secrets = [os.environ[k] for k in ("TELEGRAM_BOT_TOKEN", "SSI_API_KEY", "SSI_API_SECRET", "SUPABASE_SERVICE_ROLE_KEY")
               if len(os.environ.get(k, "")) > 8]
    if not secrets:
        return {"checked": 0, "clean": None}
    git = lambda *a: subprocess.run(["git", *a], cwd=str(ROOT), stdout=subprocess.PIPE).stdout
    clean = True
    for rev in git("rev-list", "--all").decode().split():
        for name in git("ls-tree", "-r", "--name-only", rev).decode("utf-8", "replace").split("\n"):
            if name:
                blob = git("show", rev + ":" + name).decode("utf-8", "ignore")
                clean &= not any(s in blob for s in secrets)
    return {"checked": len(secrets), "clean": clean}
