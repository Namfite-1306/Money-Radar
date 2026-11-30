"""Collect FastConnect v3 room and trade data for Foreign Flow Radar."""
import asyncio
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import InvalidOperation
from functools import lru_cache
import json
import logging
import os
import re
import sqlite3
from uuid import uuid4

from config import WHALE_TICK_VALUE, dynamic_whale_threshold
from market_store import catalog_stocks, payload
from radar import BLOCKS, CLOSE, EOD_CUTOFF, MAX_AGE, VN, Snapshot, amount, database, save_batch, session_times
from ssi import authenticate, credentials
from sync_ssi import sync_catalog, sync_completed_session
from telegram_alerts import dispatch_all, settings
from events import process_ssi_events

MARKET_URL = "wss://stream.ssi.com.vn/ws/v3"
PING = {"method": "PING_PONG", "channel": "HEARTBEAT"}


@lru_cache(maxsize=12)
def cutoffs(day, board):
    windows = list(session_times(day, board))
    return sorted({end for _, _, end in windows} | {start for _, start, _ in windows})


@dataclass
class Ticker:
    day: date
    trade_at: datetime = None
    room_at: datetime = None
    volume: int = None
    value: int = 0
    price: int = None
    buy: int = None
    sell: int = None
    room: int = None
    segment: int = 0
    trade_segment: int = 0
    last_price: int = None
    tick_side: int = 0
    whale_val: int = 0
    whale_threshold: int = WHALE_TICK_VALUE
    buy_active: int = 0
    sell_active: int = 0
    buy_active_value: int = 0
    sell_active_value: int = 0
    obi: float = None
    tw_obi: float = None
    micro_price: float = None
    _obi_weighted_sum: float = 0.0
    _obi_duration: float = 0.0
    _last_quote_at: datetime = None

    def update(self, kind, at, raw):
        if kind == "trade":
            if self.trade_at is not None and at < self.trade_at:
                return False
            price, qty, volume = (amount(raw[key]) for key in ("p", "q", "v"))
            if not price or not qty or volume < qty or volume == self.volume:
                return False
            if self.volume is not None and volume - self.volume != qty:
                self.segment += 1
                self.trade_segment += 1
                self.value = 0
                self.whale_val = 0
                self.buy_active = 0
                self.sell_active = 0
                self.buy_active_value = self.sell_active_value = 0
                self.tick_side = 0
                self.last_price = None
            if self.volume is not None:
                tick_val = price * qty
                self.value += tick_val
                thresh = self.whale_threshold or WHALE_TICK_VALUE
                if tick_val >= thresh:
                    self.whale_val += tick_val
                if self.last_price is not None:
                    if price != self.last_price:
                        self.tick_side = 1 if price > self.last_price else -1
                    if self.tick_side > 0:
                        self.buy_active += qty
                        self.buy_active_value += tick_val
                    elif self.tick_side < 0:
                        self.sell_active += qty
                        self.sell_active_value += tick_val
            self.last_price = price
            self.trade_at, self.volume, self.price = at, volume, price
        elif kind == "room":
            if self.room_at is not None and at < self.room_at:
                return False
            buy, sell = amount(raw["bv"]), amount(raw["sv"])
            if self.room_at and (buy < self.buy or sell < self.sell):
                self.segment += 1
            try:
                self.room = amount(raw.get("cr"))
            except (ValueError, InvalidOperation):
                self.room = None
            self.room_at, self.buy, self.sell = at, buy, sell
        elif kind == "quote":
            try:
                b_vol = sum(amount(raw[k]) for k in ("q1", "q2", "q3") if raw.get(k))
                a_vol = sum(amount(raw[k]) for k in ("v1", "v2", "v3") if raw.get(k))
                tot = b_vol + a_vol
                if tot > 0:
                    current_obi = (b_vol - a_vol) / tot
                    self.obi = round(current_obi, 3)
                    if self._last_quote_at is not None:
                        dt = max(0.1, min(60.0, (at - self._last_quote_at).total_seconds()))
                        self._obi_weighted_sum += current_obi * dt
                        self._obi_duration += dt
                        self.tw_obi = round(self._obi_weighted_sum / self._obi_duration, 3)
                    else:
                        self.tw_obi = self.obi
                    self._last_quote_at = at

                p_bid = raw.get("p1") or raw.get("bp1")
                p_ask = raw.get("v1_p") or raw.get("ap1") or raw.get("sp1")
                q_bid = raw.get("q1")
                q_ask = raw.get("v1")
                if p_bid and p_ask and q_bid and q_ask:
                    pb = amount(p_bid); pa = amount(p_ask); qb = amount(q_bid); qa = amount(q_ask)
                    if (qb + qa) > 0:
                        self.micro_price = round((pb * qa + pa * qb) / (qb + qa), 2)
            except (KeyError, TypeError, ValueError, InvalidOperation):
                pass
            return False
        return self.trade_at is not None and self.room_at is not None


class Feed:
    def __init__(self, symbols, whale_thresholds=None):
        self.symbols = symbols
        self.whale_thresholds = whale_thresholds or {}
        self.tickers = {}
        self.connection = uuid4().hex
        self.pending = {}
        self.events = []
        self.market_pending = {}

    def ingest(self, frame, today):
        topic = frame.get("topic")
        raw = frame.get("data")
        if not isinstance(topic, str) or not isinstance(raw, dict):
            return False
        kind = topic.lower().split(".", 1)[0]
        symbol = str(raw.get("s", "")).upper()
        board = self.symbols.get(symbol)
        if not board or kind not in {"room", "trade", "put", "quote"}:
            return False
        try:
            at = datetime.strptime(raw["t"], "%Y/%m/%d %H:%M:%S").replace(tzinfo=VN)
            if at.date() != today:
                return False
            self.events.append((today.isoformat(), board, symbol, kind, at.isoformat(), payload(raw)))
            if kind == "put":
                return True
            state = self.tickers.get(symbol)
            if state is None or state.day != today:
                thresh = self.whale_thresholds.get(symbol, WHALE_TICK_VALUE)
                state = self.tickers[symbol] = Ticker(today, whale_threshold=thresh)
            previous_volume = state.volume
            foreign_ready = state.update(kind, at, raw)
            if kind == "trade" and state.volume != previous_volume and state.trade_at == at:
                cutoff=at.replace(second=0,microsecond=0)
                if cutoff<at:cutoff+=timedelta(minutes=1)
                if any(opening<=cutoff.time()<=closing for opening,closing in BLOCKS[board]):
                    self.market_pending[cutoff, board, symbol] = (
                        cutoff.isoformat(), board, symbol, at.isoformat(), f"{self.connection}:{state.trade_segment}",
                        state.price, state.value, state.buy_active_value, state.sell_active_value, state.whale_val)
            if not foreign_ready:
                return True
        except (KeyError, TypeError, ValueError, InvalidOperation):
            return False

        stamp = max(state.trade_at, state.room_at)
        if abs(state.trade_at - state.room_at) > MAX_AGE:
            return True
        sample = Snapshot(symbol, stamp, state.buy, state.sell, state.value, state.price,
                          state.room, board, f"{self.connection}:{state.segment}", state.room_at,
                          whale_val=state.whale_val, buy_active=state.buy_active,
                          sell_active=state.sell_active, obi=state.obi,
                          tw_obi=state.tw_obi if state.tw_obi is not None else (state.obi or 0.0),
                          micro_price=state.micro_price if state.micro_price is not None else state.price)
        targets = cutoffs(today, board)
        index = bisect_left(targets, stamp)
        if index < len(targets) and targets[index] - stamp <= MAX_AGE:
            self.pending[targets[index], symbol] = sample
        if CLOSE[board] <= state.room_at.time() and stamp.time() <= EOD_CUTOFF:
            self.pending[datetime.combine(today, EOD_CUTOFF, VN), symbol] = sample
        return True

    def flush(self, state, store=None):
        from market_monitor import save_samples
        with (store or database)() as connection:
            save_samples(connection, self.market_pending.values())
            connection.executemany("INSERT OR IGNORE INTO stream_events VALUES (?, ?, ?, ?, ?, ?)",
                                   self.events)
            save_batch(connection, ((key[0], sample) for key, sample in self.pending.items()))
            feed_state(connection, state)
        self.pending.clear()
        self.events.clear()
        self.market_pending.clear()


def feed_state(connection, state):
    connection.execute("INSERT OR REPLACE INTO feed VALUES (1, ?, ?)",
                       (state, datetime.now(VN).isoformat()))


def subscription(symbols, watchlist):
    groups = BLOCKS if watchlist is None else [
        "-".join(sorted(symbols)[start:start + 20]) for start in range(0, len(symbols), 20)
    ]
    suffix = "@*" if watchlist is None else "@tick"
    return {"method": "SUBSCRIBE", "channel": "DATA",
            "topics": [f"{kind}.{group}{suffix}" for group in groups for kind in ("room", "trade", "put")]}


async def stream(socket, feed, request):
    await socket.send(json.dumps(request))
    loop = asyncio.get_running_loop()
    now = loop.time()
    ack_deadline, next_ping, next_flush = now + 10, now + 20, now + 5
    last_pong = now
    acknowledged = False
    last_market = None
    session_day = datetime.now(VN).date()
    try:
        while True:
            try:
                raw = await asyncio.wait_for(socket.recv(), timeout=2)
                frame = json.loads(raw)
            except (asyncio.TimeoutError, UnicodeError, ValueError):
                frame = None
            if isinstance(frame, dict):
                method = str(frame.get("method", "")).upper()
                if method == "SUBSCRIBE":
                    if frame.get("status") != "ok":
                        raise PermissionError("SSI từ chối đăng ký dữ liệu.")
                    acknowledged = True
                    logging.info("SSI đã chấp nhận đăng ký %s mã.", len(feed.symbols))
                    feed.flush("connected")
                if frame.get("code") in {401, 403, "401", "403"}:
                    raise PermissionError("SSI từ chối kết nối dữ liệu.")
                if method == "PING" and str(frame.get("channel", "")).upper() == "HEARTBEAT":
                    await socket.send(json.dumps({
                        "method": "PONG", "channel": "HEARTBEAT", "time": frame.get("time"),
                    }))
                    last_pong = loop.time()
                if method in {"PING_PONG", "PONG"}:
                    last_pong = loop.time()
                if acknowledged and feed.ingest(frame, session_day):
                    last_market = loop.time()
            now = loop.time()
            if datetime.now(VN).date() != session_day:
                return
            if (not acknowledged and now >= ack_deadline) or now - last_pong > 65:
                raise TimeoutError("SSI không phản hồi.")
            if now >= next_ping:
                await socket.send(json.dumps(PING))
                next_ping = now + 20
            if acknowledged and now >= next_flush:
                active = last_market is not None and now - last_market < 120
                feed.flush("receiving" if active else "connected")
                next_flush = now + 5
    finally:
        if feed.pending or feed.events or feed.market_pending:
            feed.flush("receiving")


def load_universe(token, day):
    with database() as connection:
        synced = connection.execute("SELECT as_of FROM market_sync WHERE name = 'indexes'").fetchone()
        stocks = catalog_stocks(connection)
    if not synced or synced[0] != day.isoformat() or not stocks:
        try:
            stocks = sync_catalog(token, day)
        except (OSError, ValueError) as error:
            with database() as connection:
                stocks = catalog_stocks(connection)
            if not stocks:
                raise
            logging.warning("Dùng danh mục SSI đã lưu (%s).", type(error).__name__)
    return {symbol: board for board, symbol in stocks}


def load_whale_thresholds():
    thresholds = {}
    with database() as connection:
        cols = {r["name"] for r in connection.execute("PRAGMA table_info(daily_summaries)").fetchall()}
        if "matched_value" in cols:
            for r in connection.execute("SELECT symbol, matched_value FROM daily_summaries WHERE day = (SELECT MAX(day) FROM daily_summaries)"):
                if r["matched_value"]:
                    thresholds[r["symbol"]] = dynamic_whale_threshold(r["matched_value"])
    return thresholds


async def collect(connect, keys, watchlist):
    delay = 2
    catalog_day = None
    symbols = {}
    loop = asyncio.get_running_loop()
    while True:
        connected_at = loop.time()
        try:
            with database() as connection:
                feed_state(connection, "connecting")
            token = await loop.run_in_executor(None, authenticate, keys)
            day = datetime.now(VN).date()
            if catalog_day != day:
                catalog = await loop.run_in_executor(None, load_universe, token, day)
                missing = set(watchlist or ()) - catalog.keys()
                if missing:
                    raise SystemExit("Mã ngoài danh mục cổ phiếu SSI: " + ", ".join(sorted(missing)))
                symbols = {symbol: catalog[symbol] for symbol in watchlist} if watchlist else catalog
                catalog_day = day
            whale_thresholds = await loop.run_in_executor(None, load_whale_thresholds)
            async with connect(MARKET_URL, additional_headers={"Authorization": "Bearer " + token},
                               open_timeout=12, max_size=2**20) as socket:
                await stream(socket, Feed(symbols, whale_thresholds=whale_thresholds), subscription(symbols, watchlist))
        except PermissionError as error:
            with database() as connection:
                feed_state(connection, "auth_error")
            logging.error("%s", error)
            return 1
        except Exception as error:
            if loop.time() - connected_at > 60:
                delay = 2
            logging.warning("Luồng SSI gián đoạn (%s). Kết nối lại sau %s giây.",
                            type(error).__name__, delay)
        with database() as connection:
            feed_state(connection, "retrying")
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60)


async def sync_after_close(keys):
    loop = asyncio.get_running_loop()
    while True:
        now = datetime.now(VN)
        previous = now.date() - timedelta(days=1)
        while previous.weekday() >= 5:
            previous -= timedelta(days=1)
        sessions = [previous]
        if now.weekday() < 5 and now.hour >= 16:
            sessions.append(now.date())
        for day in sessions:
            try:
                await loop.run_in_executor(None, sync_completed_session, keys, day)
            except (OSError, ValueError) as error:
                logging.warning("Đồng bộ cuối ngày SSI bị gián đoạn (%s).", type(error).__name__)
        await asyncio.sleep(300)


async def run(connect, keys, watchlist):
    daily = asyncio.create_task(sync_after_close(keys))
    detector = asyncio.create_task(detect_events())
    config = settings()
    telegram = asyncio.create_task(notify_live(config)) if config else None
    commands = asyncio.create_task(answer_commands(config)) if config else None
    cloud = start_publisher()
    maintenance = asyncio.create_task(maintain())
    tasks = [task for task in (daily, detector, telegram, commands, cloud, maintenance) if task]
    try:
        return await collect(connect, keys, watchlist)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def start_publisher():
    """Upload dashboard payloads to Supabase when it is configured; the local app keeps working without it."""
    import publish
    if not publish.configured():
        return None
    try:
        publisher = publish.build()
    except ValueError as error:
        logging.error("Không bật xuất bản Supabase: %s", error)
        return None
    logging.info("Bật xuất bản Supabase cho: %s", ", ".join(publisher.scopes))
    return asyncio.create_task(publish.publish_loop(publisher))


async def maintain():
    """Hourly retention pass; it only acts outside market hours (see retention.quiet_hours)."""
    import retention
    loop = asyncio.get_running_loop()
    while True:
        try:
            await loop.run_in_executor(None, retention.maintain_once)
        except (OSError, sqlite3.Error) as error:
            logging.warning("Dọn dữ liệu cũ bị gián đoạn (%s).", type(error).__name__)
        await asyncio.sleep(3600)


async def detect_events():
    from market_events import process as process_market_events
    loop = asyncio.get_running_loop()
    while True:
        for name, worker in (("thị trường", process_market_events), ("khối ngoại", process_ssi_events)):
            try:
                await loop.run_in_executor(None, worker)
            except (OSError, ValueError, TypeError, sqlite3.Error) as error:
                logging.warning("Chưa cập nhật được hồ sơ %s (%s).", name, type(error).__name__)
        await asyncio.sleep(45)


async def answer_commands(config):
    """Answer /start, /theodoi and /thitruong from the authorised chat (long polling, read-only)."""
    import telegram_bot
    loop = asyncio.get_running_loop()
    bot = telegram_bot.Bot(*config)
    try:
        await loop.run_in_executor(None, bot.register)
    except (OSError, ValueError) as error:
        logging.warning("Chưa đăng ký được menu lệnh Telegram (%s).", type(error).__name__)
    delay = 5
    while True:
        try:
            answered = await loop.run_in_executor(None, lambda: bot.poll_once(where="collector"))
            if answered is None:
                # `python telegram_bot.py --run` already answers; take over only if it goes quiet.
                await asyncio.sleep(30)
            delay = 5
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - the command bot must never stop the collector
            logging.warning("Bot lệnh Telegram gián đoạn (%s). Thử lại sau %s giây.", type(error).__name__, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 120)


async def notify_live(config):
    loop = asyncio.get_running_loop()
    while True:
        try:
            await loop.run_in_executor(None, dispatch_all, config)
        except Exception as error:
            logging.warning("Kiểm tra cảnh báo Telegram bị gián đoạn (%s).", type(error).__name__)
        await asyncio.sleep(45)


def setup_logging():
    """Console plus a size-capped file so a months-long collector cannot fill the disk."""
    from logging.handlers import RotatingFileHandler
    from radar import ROOT, console_utf8
    console_utf8()
    folder = ROOT / "data" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handlers = [logging.StreamHandler(),
                RotatingFileHandler(str(folder / "collector.log"), maxBytes=2_000_000,
                                    backupCount=5, encoding="utf-8")]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=handlers)


def main():
    try:
        keys = credentials()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    config = os.getenv("RADAR_SYMBOLS", "ALL").strip().upper()
    watchlist = None if config == "ALL" else list(dict.fromkeys(s.strip() for s in config.split(",")))
    if watchlist is not None and any(not re.fullmatch(r"[A-Z0-9]{1,12}", s) for s in watchlist):
        raise SystemExit("RADAR_SYMBOLS phải là ALL hoặc danh sách mã chữ/số cách nhau bởi dấu phẩy.")
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        raise SystemExit("Cài bộ thu bằng python -m pip install -r requirements.txt.") from None
    setup_logging()
    try:
        return asyncio.run(run(connect, keys, watchlist))
    except KeyboardInterrupt:
        with database() as connection:
            feed_state(connection, "stopped")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
