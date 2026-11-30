"""Telegram command bot: /start, /theodoi, /thitruong.

The collector host holds the data, so the bot long-polls ``getUpdates`` from there (Vercel is serverless
and cannot keep a poller). Only the configured chat may use it. Replies are read-only: they never change
the watchlist, send alerts or call SSI.

    python telegram_bot.py --register            # publish the command menu to Telegram
    python telegram_bot.py --preview thitruong   # print a reply without sending anything

Telegram cannot colour text, so colour comes from emoji (green/red/yellow circles and squares) plus bold,
italic and monospace in HTML parse mode. Every dynamic value is HTML-escaped.
"""
import argparse
from datetime import datetime, timedelta
from html import escape
import json
import logging
import os
import re
import time
from urllib.request import Request, build_opener

from config import MARKET_VIEW_MIN_PRESSURE, MARKET_VIEW_TOP, TELEGRAM_MAX_AGE, WATCHLIST_LINES
from health import market_open
from market_monitor import preferences, stored_windows, urgent
from radar import VN, console_utf8, database, load_env
from ssi import NoRedirect

COMMANDS = [("start", "Giới thiệu và hướng dẫn"), ("theodoi", "Mã đang theo dõi"),
            ("thitruong", "Mã có dòng tiền biến động toàn thị trường"), ("help", "Danh sách lệnh")]
STATE = "CREATE TABLE IF NOT EXISTS telegram_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
SYMBOL = re.compile(r"[A-Z0-9]{1,12}")
DISCLAIMER = ("<i>Ước lượng tick rule trên toàn thị trường, không phải tiền vào doanh nghiệp "
              "và không phải khuyến nghị mua/bán.</i>")
CACHE_SECONDS = 30


# ---- formatting ---------------------------------------------------------------------------
def tone(value):
    return "🟢" if value > 0 else "🔴" if value < 0 else "🟡"


def money(value):
    return "{:+.2f} tỷ".format(value / 1e9)


def percent(value, digits=1):
    return "{:+.{d}f}%".format(value * 100, d=digits)


def bar(ratio):
    """Five squares, one per 10 points of the window's turnover, in the side's colour."""
    filled = min(5, int(round(abs(ratio) / .10)))
    mark = "🟩" if ratio > 0 else "🟥" if ratio < 0 else "🟨"
    return mark * filled + "⬜" * (5 - filled)


def clock(stamp):
    return datetime.fromisoformat(stamp).astimezone(VN).strftime("%H:%M")


def banner(now, rows):
    """Say plainly when the numbers are not live."""
    if not rows:
        return "⚪ Chưa có cửa sổ giao dịch hợp lệ."
    newest = max(datetime.fromisoformat(r["observed"]) for r in rows)
    label = "{} {}".format(newest.astimezone(VN).strftime("%d/%m"), newest.astimezone(VN).strftime("%H:%M"))
    if not market_open(now):
        return "🌙 Ngoài giờ giao dịch · dữ liệu phiên gần nhất <code>{}</code>".format(label)
    if now - newest > timedelta(minutes=10):
        return "⚠️ <b>Dữ liệu cũ</b> · cập nhật lần cuối <code>{}</code>; kiểm tra bộ thu".format(label)
    return "⏱️ Cập nhật <code>{}</code>".format(newest.astimezone(VN).strftime("%H:%M"))


def line(row, watched=False, hot=False):
    star = "⭐ " if watched else ""
    return "{tone} {star}<b>{symbol}</b> <i>({board})</i> · <code>{net}</code> · <code>{ratio}</code> GTGD · giá <code>{price}</code>{hot}\n      {bar}".format(
        tone=tone(row["pressure"]), star=star, symbol=escape(row["symbol"]), board=escape(row["board"]),
        net=money(row["pressure"]), ratio=percent(row["pressure_ratio"]), price=percent(row["price_return"], 2),
        bar=bar(row["pressure_ratio"]), hot=" 🔥" if hot else "")


def latest_by_symbol(rows):
    newest = {}
    for row in rows:
        key = row["board"], row["symbol"]
        if key not in newest or newest[key]["slot"] < row["slot"]:
            newest[key] = row
    return list(newest.values())


# ---- data ---------------------------------------------------------------------------------
def symbol_window(db, symbol, now):
    rows = stored_windows(db, now, None, symbol)
    return max(rows, key=lambda r: (r["day"], r["slot"]), default=None)


_market_cache = {"at": 0.0, "rows": []}


def market_rows(db, now):
    """All symbols' newest windows. Computing them is the slow part, so reuse for a few seconds."""
    if time.monotonic() - _market_cache["at"] > CACHE_SECONDS:
        _market_cache.update(at=time.monotonic(), rows=latest_by_symbol(stored_windows(db, now)))
    return _market_cache["rows"]


# ---- replies ------------------------------------------------------------------------------
def start_text(db, now):
    prefs = preferences(db)
    alerts = ("🔔 Thông báo tự động: <b>BẬT</b> · {} mã".format(len(prefs["symbols"]))
              if prefs["enabled"] and prefs["symbols"] else "🔕 Thông báo tự động: <b>TẮT</b>")
    link = os.getenv("RADAR_PUBLIC_URL", "").strip()
    footer = "\n🔗 {}".format(escape(link)) if re.fullmatch(r"https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~%/-]*)?", link) else ""
    return ("🛰️ <b>RA-ĐA DÒNG TIỀN</b>\n"
            "Mình theo dõi áp lực mua/bán cổ phiếu <b>HOSE · HNX · UPCoM</b> và báo khi danh mục của bạn biến động.\n\n"
            "📌 <b>Lệnh</b>\n"
            "/theodoi — 📋 mã đang theo dõi\n"
            "/theodoi <code>HPG</code> — 🔎 chi tiết một mã\n"
            "/thitruong — 🌐 mã có dòng tiền biến động\n"
            "/help — ❓ danh sách lệnh\n\n"
            "{alerts}\n"
            "🟢 áp lực mua · 🔴 áp lực bán · 🟡 cân bằng · ⭐ mã trong danh mục · 🔥 vượt ngưỡng cảnh báo\n\n"
            "{disclaimer}{footer}").format(alerts=alerts, disclaimer=DISCLAIMER, footer=footer)


def watchlist_text(db, now):
    prefs = preferences(db)
    if not prefs["symbols"]:
        return ("📋 <b>DANH MỤC THEO DÕI</b>\n\n"
                "📭 Chưa có mã nào. Mở dashboard cục bộ → <b>Theo dõi cổ phiếu</b>, nhập mã rồi lưu danh mục.\n"
                "🌐 Xem toàn thị trường: /thitruong")
    found, missing = [], []
    for symbol in prefs["symbols"]:
        row = symbol_window(db, symbol, now)
        (found if row else missing).append(row or symbol)
    found.sort(key=lambda r: -abs(r["pressure"]))
    shown = found[:WATCHLIST_LINES]
    parts = ["📋 <b>DANH MỤC THEO DÕI</b> · {} mã".format(len(prefs["symbols"])), banner(now, found), ""]
    parts += [line(row, hot=urgent(row, prefs)) for row in shown]
    if len(found) > len(shown):
        parts.append("… và {} mã khác. Gõ /theodoi <code>MÃ</code> để xem từng mã.".format(len(found) - len(shown)))
    if missing:
        parts.append("⚪ Chưa có cửa sổ hợp lệ: " + ", ".join("<code>{}</code>".format(escape(s)) for s in missing[:20]))
    parts += ["", "🔔 Cảnh báo: {state} · ≥ <code>{net:.2f} tỷ</code> · ≥ <code>{ratio:.0f}%</code> GTGD".format(
        state="<b>BẬT</b>" if prefs["enabled"] else "<b>TẮT</b>", net=prefs["min_net"] / 1e9, ratio=prefs["min_ratio"] * 100),
        DISCLAIMER]
    return "\n".join(parts)


def symbol_text(db, symbol, now):
    prefs = preferences(db)
    row = symbol_window(db, symbol, now)
    watched = symbol in prefs["symbols"]
    if not row:
        return ("🔎 <b>{}</b>\n\n⚪ Chưa có cửa sổ giao dịch hợp lệ cho mã này (mã không có trong dữ liệu hoặc ít giao dịch)."
                .format(escape(symbol)))
    side = "ÁP LỰC MUA" if row["pressure"] > 0 else "ÁP LỰC BÁN" if row["pressure"] < 0 else "CÂN BẰNG"
    trend = "📈" if row["price_return"] > 0 else "📉" if row["price_return"] < 0 else "➖"
    return "\n".join([
        "🔎 <b>{}</b> <i>({})</i>{}".format(escape(symbol), escape(row["board"]), " ⭐" if watched else ""),
        banner(now, [row]), "",
        "{} <b>{}</b> {}".format(tone(row["pressure"]), side, "🔥" if urgent(row, prefs) else ""),
        "{} {} GTGD".format(bar(row["pressure_ratio"]), percent(row["pressure_ratio"])),
        "💰 Áp lực ròng: <code>{}</code>".format(money(row["pressure"])),
        "🟢 Mua chủ động: <code>{:.2f} tỷ</code> · 🔴 Bán chủ động: <code>{:.2f} tỷ</code>".format(
            row["buy_pressure"] / 1e9, row["sell_pressure"] / 1e9),
        "{} Giá 5 phút: <code>{}</code> · <code>{:,.0f}</code>".format(trend, percent(row["price_return"], 2), row["price"]),
        "🧾 GTGD cửa sổ: <code>{:.2f} tỷ</code> · phân loại được <code>{:.0f}%</code>".format(
            row["turnover"] / 1e9, row["coverage"] * 100),
        "🐋 Lệnh lớn: <code>{:.2f} tỷ</code>".format(row.get("large_value", 0) / 1e9),
        "", DISCLAIMER])


def market_text(db, now):
    prefs = preferences(db)
    rows = [r for r in market_rows(db, now) if r["coverage"] >= prefs["min_coverage"]
            and abs(r["pressure"]) >= MARKET_VIEW_MIN_PRESSURE]
    head = ["🌐 <b>THỊ TRƯỜNG · DÒNG TIỀN BIẾN ĐỘNG</b>", banner(now, market_rows(db, now)), ""]
    if not rows:
        return "\n".join(head + ["😴 Chưa có mã nào có áp lực ≥ <code>{:.2f} tỷ</code>.".format(MARKET_VIEW_MIN_PRESSURE / 1e9),
                                 "", DISCLAIMER])
    buys = sorted((r for r in rows if r["pressure"] > 0), key=lambda r: -r["pressure"])[:MARKET_VIEW_TOP]
    sells = sorted((r for r in rows if r["pressure"] < 0), key=lambda r: r["pressure"])[:MARKET_VIEW_TOP]
    mark = lambda row: line(row, row["symbol"] in prefs["symbols"], urgent(row, prefs))  # noqa: E731
    parts = head
    parts += ["🟢 <b>ÁP LỰC MUA NỔI BẬT</b>"] + ([mark(r) for r in buys] or ["      —"]) + [""]
    parts += ["🔴 <b>ÁP LỰC BÁN NỔI BẬT</b>"] + ([mark(r) for r in sells] or ["      —"]) + [""]
    parts += ["📊 {} mã vượt <code>{:.2f} tỷ</code> trong {} mã có cửa sổ hợp lệ".format(
        len(rows), MARKET_VIEW_MIN_PRESSURE / 1e9, len(market_rows(db, now))),
        "🔎 Chi tiết: /theodoi <code>MÃ</code>", "", DISCLAIMER]
    return "\n".join(parts)


def help_text():
    return ("❓ <b>HƯỚNG DẪN</b>\n\n"
            "/start — 🛰️ giới thiệu\n"
            "/theodoi — 📋 mã trong danh mục theo dõi\n"
            "/theodoi <code>HPG</code> — 🔎 chi tiết một mã\n"
            "/thitruong — 🌐 mã có dòng tiền biến động\n\n"
            "🟢 mua · 🔴 bán · 🟡 cân bằng · ⭐ trong danh mục · 🔥 vượt ngưỡng cảnh báo")


def parse(text):
    """'/theodoi@MyBot hpg' -> ('theodoi', 'HPG'); None when it is not a command."""
    if not isinstance(text, str) or not text.startswith("/"):
        return None
    head, _, rest = text.strip().partition(" ")
    command = head[1:].split("@", 1)[0].lower()
    return command, rest.strip().upper()


def reply_for(text, now=None, store=None):
    """Reply text for a command, or None to stay silent."""
    parsed = parse(text)
    if parsed is None:
        return None
    command, argument = parsed
    now = now or datetime.now(VN)
    store = store or database
    if command == "help":
        return help_text()
    if command not in {"start", "theodoi", "thitruong"}:
        return "🤔 Mình chưa hiểu lệnh này. Gõ /help để xem danh sách lệnh."
    with store() as db:
        if command == "start":
            return start_text(db, now)
        if command == "thitruong":
            return market_text(db, now)
        if argument:
            if not SYMBOL.fullmatch(argument):
                return "⚠️ Mã không hợp lệ. Ví dụ: /theodoi <code>HPG</code>"
            return symbol_text(db, argument, now)
        return watchlist_text(db, now)


# ---- Telegram transport -------------------------------------------------------------------
class Bot:
    def __init__(self, token, chat, store=None, opener=None):
        self.token, self.chat = token, str(chat)
        self.store = store or database
        self.opener = opener or build_opener(NoRedirect())
        self.warned = set()

    def call(self, method, payload=None, timeout=15):
        url = "https://api.telegram.org/bot{}/{}".format(self.token, method)
        request = Request(url, data=json.dumps(payload or {}).encode(), headers={"Content-Type": "application/json"})
        with self.opener.open(request, timeout=timeout) as response:
            result = json.load(response)
        if not result.get("ok"):
            raise ValueError("Telegram rejected " + method)
        return result["result"]

    def register(self):
        self.call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})

    def offset(self):
        with self.store() as db:
            db.execute(STATE)
            row = db.execute("SELECT value FROM telegram_state WHERE key='offset'").fetchone()
        return int(row[0]) if row else None

    def remember(self, update_id):
        with self.store() as db:
            db.execute(STATE)
            db.execute("INSERT OR REPLACE INTO telegram_state VALUES ('offset', ?)", (str(update_id + 1),))

    def send(self, text):
        self.call("sendMessage", {"chat_id": self.chat, "text": text, "parse_mode": "HTML",
                                  "disable_web_page_preview": True})

    def handle(self, update, now=None):
        message = update.get("message") or {}
        chat = str((message.get("chat") or {}).get("id", ""))
        now = now or datetime.now(VN)
        if chat != self.chat:
            if chat and chat not in self.warned:
                self.warned.add(chat)
                logging.warning("Bỏ qua lệnh Telegram từ cuộc trò chuyện không được phép.")
            return False
        sent = message.get("date")
        if not isinstance(sent, int) or now.timestamp() - sent > TELEGRAM_MAX_AGE:
            return False  # a command answered hours later is just confusing
        reply = reply_for(message.get("text"), now, self.store)
        if reply:
            self.send(reply)
        return bool(reply)

    def poll_once(self, wait=10, now=None):
        """Fetch and answer pending commands; blocks up to ``wait`` seconds when idle."""
        offset = self.offset()
        params = {"timeout": wait, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        answered = 0
        for update in self.call("getUpdates", params, timeout=wait + 10):
            try:
                answered += self.handle(update, now)
            except (OSError, ValueError, KeyError, TypeError) as error:
                logging.warning("Không trả lời được lệnh Telegram (%s).", type(error).__name__)
            self.remember(update["update_id"])
        return answered


def settings():
    load_env()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) and re.fullmatch(r"-?[0-9]+", chat):
        return token, chat
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--register", action="store_true", help="đăng ký menu lệnh với Telegram")
    parser.add_argument("--preview", metavar="LỆNH", help="in nội dung trả lời (ví dụ: thitruong, 'theodoi HPG')")
    args = parser.parse_args(argv)
    console_utf8()
    if args.preview:
        print(reply_for("/" + args.preview.lstrip("/")))
        return 0
    config = settings()
    if not config:
        raise SystemExit("Cần TELEGRAM_BOT_TOKEN và TELEGRAM_CHAT_ID (số) trong .env.")
    if args.register:
        Bot(*config).register()
        print("Đã đăng ký menu lệnh: " + ", ".join("/" + c for c, _ in COMMANDS))
        return 0
    parser.error("Dùng --register hoặc --preview. Bot chạy cùng collect_ssi.py.")


if __name__ == "__main__":
    raise SystemExit(main())
