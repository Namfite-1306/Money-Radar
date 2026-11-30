"""Telegram command bot: /start, /theodoi, /thitruong. Every message gets an answer.

The collector host holds the data, so the bot long-polls ``getUpdates`` from there (Vercel is serverless
and cannot keep a poller). Only the configured chat may use it. Replies are read-only: they never change
the watchlist, send alerts or call SSI.

    python telegram_bot.py --register            # publish the command menu to Telegram
    python telegram_bot.py --preview thitruong   # print a reply without sending anything

Telegram cannot colour text, so colour comes from emoji (green/red/yellow circles and squares) plus bold,
italic and monospace in HTML parse mode. Every dynamic value is HTML-escaped.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime, timedelta
from html import escape
import json
import logging
import os
import re
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener
from uuid import uuid4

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
SLOW_AFTER = 2.5        # seconds of silence before the user is told we are still working
GIVE_UP_AFTER = 40      # seconds before the user is told it failed
CLAIM_FRESH = 45        # a poller that refreshed within this many seconds owns the bot
GUEST_EVERY = 600       # at most one refusal per stranger chat per this many seconds

NOT_TEXT = "📎 Mình chỉ đọc tin nhắn văn bản và lệnh. Gõ /help để xem danh sách lệnh."
PLAIN_TEXT = ("💬 Mình hiểu các lệnh bắt đầu bằng dấu <b>/</b>:\n"
              "/theodoi — 📋 mã đang theo dõi\n"
              "/thitruong — 🌐 mã có dòng tiền biến động\n"
              "/start — 🛰️ giới thiệu · /help — ❓ hướng dẫn")
FAILED = "😵 Mình gặp lỗi khi xử lý. Bạn thử lại sau ít phút nhé; nếu lặp lại, kiểm tra bộ thu."
WORKING = "⏳ Mình đang tính, chờ vài giây nhé…"
TOO_SLOW = "⚠️ Xử lý quá lâu nên mình dừng lại. Bạn thử gửi lại lệnh sau ít phút; nếu lặp lại, kiểm tra bộ thu."


class Conflict(Exception):
    """Telegram refused getUpdates because another process is already polling this bot."""


def compose(text, now, store):
    """Reply for any text: commands get their answer, everything else gets guidance."""
    return reply_for(text, now, store) or PLAIN_TEXT


class Bot:
    def __init__(self, token, chat, store=None, opener=None, slow_after=SLOW_AFTER, give_up_after=GIVE_UP_AFTER):
        self.token, self.chat = token, str(chat)
        self.store = store or database
        self.opener = opener or build_opener(NoRedirect())
        self.slow_after, self.give_up_after = slow_after, give_up_after
        self.owner = uuid4().hex
        self.guests = {}
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bot-reply")

    # -- Telegram API
    def call(self, method, payload=None, timeout=15):
        url = "https://api.telegram.org/bot{}/{}".format(self.token, method)
        request = Request(url, data=json.dumps(payload or {}).encode(), headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except HTTPError as error:
            if error.code == 409:
                raise Conflict("Another process is polling this bot") from None
            raise
        if not result.get("ok"):
            raise ValueError("Telegram rejected " + method)
        return result["result"]

    def register(self):
        self.call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})

    def send(self, text, chat=None, attempts=3):
        """Send one reply. A reset connection is common on unstable links, and an unanswered message is the worst
        outcome for the user, so a few quick retries are worth the tiny risk of a duplicate."""
        for attempt in range(1, attempts + 1):
            try:
                self.call("sendMessage", {"chat_id": chat or self.chat, "text": text, "parse_mode": "HTML",
                                          "disable_web_page_preview": True})
                return
            except OSError:
                if attempt == attempts:
                    raise
                time.sleep(1.5 * attempt)

    def typing(self, chat):
        try:
            self.call("sendChatAction", {"chat_id": chat, "action": "typing"}, timeout=5)
        except (OSError, ValueError):
            pass  # cosmetic only

    # -- state
    def offset(self):
        with self.store() as db:
            db.execute(STATE)
            row = db.execute("SELECT value FROM telegram_state WHERE key='offset'").fetchone()
        return int(row[0]) if row else None

    def remember(self, update_id):
        with self.store() as db:
            db.execute(STATE)
            db.execute("INSERT OR REPLACE INTO telegram_state VALUES ('offset', ?)", (str(update_id + 1),))

    def claim(self, now=None, where="bot"):
        """Only one process may poll (Telegram rejects two). Refreshes this process's heartbeat."""
        now = now or datetime.now(VN)
        with self.store() as db:
            db.execute(STATE)
            row = db.execute("SELECT value FROM telegram_state WHERE key='poller'").fetchone()
            if row:
                other = json.loads(row[0])
                fresh = (now - datetime.fromisoformat(other["at"])).total_seconds() < CLAIM_FRESH
                if fresh and other.get("owner") != self.owner:
                    return False
            db.execute("INSERT OR REPLACE INTO telegram_state VALUES ('poller', ?)", (json.dumps(
                {"owner": self.owner, "pid": os.getpid(), "where": where, "at": now.isoformat()}),))
        return True

    # -- answering
    def guest_due(self, chat):
        last = self.guests.get(chat)
        if last is not None and time.monotonic() - last < GUEST_EVERY:
            return False
        self.guests[chat] = time.monotonic()
        return True

    def respond(self, text, chat, now):
        """Compute the reply off the polling thread so a slow query can be announced instead of looking like silence."""
        future = self.pool.submit(compose, text, now, self.store)
        try:
            return future.result(timeout=self.slow_after)
        except FuturesTimeout:
            self.typing(chat)
            try:
                self.send(WORKING, chat)
            except (OSError, ValueError):
                pass
            try:
                return future.result(timeout=max(.1, self.give_up_after - self.slow_after))
            except FuturesTimeout:
                return TOO_SLOW
            except Exception:  # noqa: BLE001 - the user must always get an answer
                logging.exception("Lệnh Telegram lỗi")
                return FAILED
        except Exception:  # noqa: BLE001
            logging.exception("Lệnh Telegram lỗi")
            return FAILED

    def handle(self, update, now=None):
        """Answer one update. Returns True when a reply was sent."""
        message = update.get("message")
        if not isinstance(message, dict):
            return False
        info = message.get("chat") or {}
        chat = str(info.get("id", ""))
        private = info.get("type") == "private"
        text = message.get("text")
        now = now or datetime.now(VN)
        if not chat:
            return False
        if chat != self.chat:
            # A stranger (or the owner on a different chat) gets one polite answer, with the id needed to fix setup.
            if private and self.guest_due(chat):
                self.send("🔒 Bot này là riêng tư. Chat ID của bạn: <code>{}</code>.\n"
                          "Chủ bot cần đặt <code>TELEGRAM_CHAT_ID</code> bằng số này trong <code>.env</code> "
                          "rồi khởi động lại bộ thu để dùng bot.".format(escape(chat)), chat)
                return True
            return False
        is_command = isinstance(text, str) and text.startswith("/")
        if not private and not is_command:
            return False  # in a group, ordinary chatter is not for us
        if not isinstance(text, str) or not text.strip():
            self.send(NOT_TEXT, chat)
            return True
        reply = self.respond(text, chat, now)
        sent = message.get("date")
        if isinstance(sent, int) and now.timestamp() - sent > TELEGRAM_MAX_AGE:
            when = datetime.fromtimestamp(sent, VN).strftime("%H:%M %d/%m")
            reply = "⏰ <i>Bạn gửi lúc {}, khi đó mình chưa online nên giờ mới trả lời.</i>\n\n".format(when) + reply
        self.send(reply, chat)
        return True

    def poll_once(self, wait=10, now=None, where="bot"):
        """Fetch and answer pending messages; blocks up to ``wait`` seconds when idle. None = not the poller."""
        if not self.claim(now, where):
            return None
        offset = self.offset()
        params = {"timeout": wait, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        answered = 0
        for update in self.call("getUpdates", params, timeout=wait + 10):
            try:
                answered += self.handle(update, now)
            except (OSError, ValueError, KeyError, TypeError) as error:
                logging.warning("Không trả lời được tin Telegram (%s).", type(error).__name__)
            self.remember(update["update_id"])
        return answered


def settings():
    load_env()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) and re.fullmatch(r"-?[0-9]+", chat):
        return token, chat
    return None


def run_forever(bot):
    """Standalone poller (no SSI credentials needed). Exits if the collector already runs the bot."""
    console_utf8()
    bot.register()
    delay = 5
    print("Bot đang chạy. Nhấn Ctrl+C để dừng.", flush=True)
    while True:
        try:
            if bot.poll_once(where="standalone") is None:
                print("Một tiến trình khác (thường là collect_ssi.py) đang trả lời lệnh Telegram; thoát.")
                return 0
            delay = 5
        except Conflict:
            print("Telegram báo có tiến trình khác đang nhận tin của bot này; thoát.")
            return 1
        except (OSError, ValueError) as error:
            logging.warning("Bot gián đoạn (%s). Thử lại sau %s giây.", type(error).__name__, delay)
            time.sleep(delay)
            delay = min(delay * 2, 120)


def status(config, store=None):
    """What is the bot doing? Heartbeat of the local poller plus what Telegram still has queued."""
    bot = Bot(*config, store=store)
    lines = []
    with bot.store() as db:
        db.execute(STATE)
        row = db.execute("SELECT value FROM telegram_state WHERE key='poller'").fetchone()
    if row:
        beat = json.loads(row[0])
        age = (datetime.now(VN) - datetime.fromisoformat(beat["at"])).total_seconds()
        alive = age < CLAIM_FRESH
        lines.append("{} Tiến trình trả lời lệnh ({}): nhịp cuối {:.0f} giây trước".format(
            "🟢" if alive else "🔴 (không còn chạy)", beat.get("where", "?"), age))
    else:
        lines.append("🔴 Chưa có tiến trình nào từng trả lời lệnh. Chạy: python telegram_bot.py --run")
    info = bot.call("getWebhookInfo")
    lines.append("Tin đang chờ trên Telegram: {}{}".format(
        info.get("pending_update_count", 0), " (webhook đang bật, sẽ chặn bot)" if info.get("url") else ""))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", action="store_true", help="chạy bot độc lập (không cần bộ thu hay khóa SSI)")
    parser.add_argument("--status", action="store_true", help="kiểm tra bot có đang chạy và còn bao nhiêu tin chờ")
    parser.add_argument("--register", action="store_true", help="đăng ký menu lệnh với Telegram")
    parser.add_argument("--preview", metavar="LỆNH", help="in nội dung trả lời (ví dụ: thitruong, 'theodoi HPG')")
    args = parser.parse_args(argv)
    console_utf8()
    if args.preview:
        print(compose("/" + args.preview.lstrip("/"), datetime.now(VN), database))
        return 0
    config = settings()
    if not config:
        raise SystemExit("Cần TELEGRAM_BOT_TOKEN và TELEGRAM_CHAT_ID (số) trong .env.")
    if args.register:
        Bot(*config).register()
        print("Đã đăng ký menu lệnh: " + ", ".join("/" + c for c, _ in COMMANDS))
        return 0
    if args.status:
        print(status(config))
        return 0
    if args.run:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
        try:
            return run_forever(Bot(*config))
        except KeyboardInterrupt:
            return 0
    parser.error("Dùng --run, --status, --register hoặc --preview.")


if __name__ == "__main__":
    raise SystemExit(main())
