"""Plain-text preview of the Telegram /thitruong reply for the video. It reads a throw-away database filled with
simulated samples and sends NOTHING: only the bot's reply-composing code is used."""
from datetime import datetime, timedelta
from html import unescape
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import market_monitor as monitor  # noqa: E402
import telegram_bot as bot  # noqa: E402
from market_store import save_catalog  # noqa: E402
from radar import VN, database  # noqa: E402

START = datetime(2026, 11, 16, 9, 15, tzinfo=VN)
SYMBOLS = {"HPG": (600_000_000, 200_000_000, 10), "VCB": (100_000_000, 650_000_000, -10),
           "FPT": (310_000_000, 300_000_000, 10), "SSI": (520_000_000, 180_000_000, 8)}


def preview():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "preview.sqlite3"
        with database(path) as db:
            save_catalog(db, START.date().isoformat(), {"HOSE": [{"symbol": s, "stockType": "Stock"} for s in SYMBOLS]})
            for symbol, (buy, sell, step) in SYMBOLS.items():
                for i in range(9):
                    at = (START + timedelta(minutes=i)).isoformat()
                    db.execute("INSERT INTO market_samples VALUES (?,?,?,?,?,?,?,?,?,?)",
                               (at, "HOSE", symbol, at, "s", 25000.0 + i * step, (i + 1) * 1_000_000_000,
                                (i + 1) * buy, (i + 1) * sell, (i + 1) * 100_000_000))
        with database(path) as db:
            monitor.save_preferences(db, dict(symbols=["HPG", "VCB"], min_net=1e8, min_ratio=.2, min_coverage=.6,
                                              enabled=True, revision=0))
        bot._market_cache.update(at=0.0, rows=[])
        text = bot.reply_for("/thitruong", START + timedelta(minutes=8, seconds=10), lambda: database(path))
    return unescape(re.sub(r"</?(b|i|code)>", "", text))
