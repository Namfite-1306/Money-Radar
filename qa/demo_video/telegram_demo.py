"""Run the Telegram functions for real, once, with SIMULATED market data, and keep the evidence for the video.

    py -3.14 qa/demo_video/telegram_demo.py

* the alert notifier (telegram_alerts.dispatch, the same code the collector runs) sends one digest;
* the command bot (telegram_bot.Bot.handle, the same code that answers messages) answers /start, /theodoi, /thitruong.

Every message is sent to the owner's own chat and starts with a DEMO label, because the numbers are simulated.
The Telegram API reply (message_id, time) is recorded as proof of delivery. Chat id and token are never saved.
"""
from datetime import datetime, timedelta
from html import escape
import json
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import market_monitor as monitor  # noqa: E402
import telegram_alerts  # noqa: E402
import telegram_bot as bot_module  # noqa: E402
from market_store import save_catalog  # noqa: E402
from radar import VN, database  # noqa: E402

OUT = ROOT / "data" / "deliverables" / "telegram-demo.json"
START = datetime(2026, 11, 16, 9, 15, tzinfo=VN)
SYMBOLS = {"HPG": (600_000_000, 200_000_000, 10), "VCB": (100_000_000, 650_000_000, -10),
           "FPT": (310_000_000, 300_000_000, 10), "SSI": (520_000_000, 180_000_000, 8)}
LABEL = "🧪 DEMO · dữ liệu MÔ PHỎNG, không phải thị trường thật"


def populate(path):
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


def clock(epoch):
    return datetime.fromtimestamp(epoch, VN).strftime("%H:%M:%S %d/%m/%Y")


def run():
    config = bot_module.settings()
    if not config:
        raise SystemExit("Cần TELEGRAM_BOT_TOKEN và TELEGRAM_CHAT_ID (số) trong .env.")
    sent, groups = [], []
    with TemporaryDirectory() as directory:
        path = Path(directory) / "telegram-demo.sqlite3"
        populate(path)

        def store():
            return database(path)
        bot = bot_module.Bot(config[0], config[1], store=store)
        original = bot.call

        def call(method, payload=None, timeout=15):
            result = original(method, payload, timeout)
            if method == "sendMessage":
                sent.append({"text": payload["text"], "html": payload.get("parse_mode") == "HTML",
                             "message_id": result["message_id"], "date": result["date"]})
            return result
        bot.call = call
        now = START + timedelta(minutes=8, seconds=10)

        def labelled_send(token, chat, text):
            for attempt in range(6):  # this link resets connections now and then; retry before giving up
                try:
                    bot.call("sendMessage", {"chat_id": chat, "text": LABEL + "\n" + text, "disable_web_page_preview": True})
                    return
                except OSError:
                    if attempt == 5:
                        raise
                    time.sleep(2)

        real_compose = bot_module.compose

        def labelled_compose(text, when, owner):
            return "<b>%s</b>\n\n%s" % (escape(LABEL), real_compose(text, when, owner))
        with patch.object(telegram_alerts, "database", store), patch.object(telegram_alerts, "send", labelled_send):
            telegram_alerts.dispatch(config, now)
        groups.append((None, 0, len(sent)))
        with patch.object(bot_module, "compose", labelled_compose):
            for number, command in enumerate(("/start", "/theodoi", "/thitruong"), 1):
                before = len(sent)
                update = {"update_id": number, "message": {"text": command, "date": int(now.timestamp()),
                                                          "chat": {"id": int(config[1]), "type": "private"}}}
                bot.handle(update, now)
                groups.append((command, before, len(sent)))
    messages = []
    for command, first, last in groups:
        if command:
            messages.append({"side": "user", "text": command, "message_id": None,
                             "time": clock(sent[first]["date"] - 1)[:5]})
        for item in sent[first:last]:
            messages.append({"side": "bot", "text": item["text"], "html": item["html"], "message_id": item["message_id"],
                             "time": clock(item["date"])[:5], "full_time": clock(item["date"])})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"label": LABEL, "messages": messages, "count": len(sent)}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    return len(sent)


if __name__ == "__main__":
    print("Đã gửi {} tin Telegram thật (nội dung mô phỏng, có nhãn DEMO).".format(run()))
