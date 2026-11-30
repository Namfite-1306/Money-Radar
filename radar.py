"""Store SSI observations and derive reproducible intraday windows."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from math import isfinite
from statistics import median
import os
import random
import re
import sqlite3

from config import (HISTORY_SESSIONS, MIN_HISTORY, MIN_SPREAD, RULE_HIGH_Q, RULE_LOW_Q)
from market_store import SCHEMA

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "radar-ssi.sqlite3"
VN = timezone(timedelta(hours=7), "Asia/Ho_Chi_Minh")
SYMBOLS = "ACB,CTG,FPT,HPG,MBB,MSN,SSI,STB,TCB,VCB,VHM,VPB".split(",")
MINUTES = 15
MAX_AGE = timedelta(minutes=5)
BLOCKS = {
    "HOSE": ((time(9, 15), time(11, 30)), (time(13), time(14, 30))),
    "HNX": ((time(9), time(11, 30)), (time(13), time(14, 30))),
    "UPCOM": ((time(9), time(11, 30)), (time(13), time(15))),
}
CLOSE = {"HOSE": time(14, 45), "HNX": time(15), "UPCOM": time(15)}
EOD_CUTOFF = time(15, 5)
DEMO_INJECTIONS = {"HPG": .22, "FPT": .13, "VCB": -.15, "MBB": .09}


def console_utf8():
    """Vietnamese output must not crash on a legacy Windows code page."""
    import sys
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def load_env():
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key.strip()):
                os.environ.setdefault(key.strip().upper(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Snapshot:
    symbol: str
    at: datetime
    buy: int
    sell: int
    value: int
    price: float
    room: int = None
    board: str = "HOSE"
    segment: str = ""
    room_at: datetime = None
    whale_val: int = 0
    buy_active: int = 0
    sell_active: int = 0
    obi: float = 0.0
    tw_obi: float = 0.0
    micro_price: float = 0.0


def amount(value):
    number = Decimal(str(value))
    if not number.is_finite() or not 0 <= number < 2**63 or number != int(number):
        raise ValueError("Invalid cumulative amount")
    return int(number)


def daily_foreign_value(board, value):
    if value in (None, ""):
        return None
    # SSI REST returns foreign values in thousands of VND on HNX and UPCoM.
    scale = 1000 if board in {"HNX", "UPCOM"} else 1
    return amount(Decimal(str(value)) * scale)


@contextmanager
def database(path=DB):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA foreign_keys = ON")
        from market_monitor import SCHEMA as MONITOR_SCHEMA
        connection.executescript(MONITOR_SCHEMA)
        if "source" not in {r["name"] for r in connection.execute("PRAGMA table_info(market_events)")}:
            connection.execute("ALTER TABLE market_events ADD COLUMN source TEXT NOT NULL DEFAULT 'ssi'")
        if "direction" not in {r["name"] for r in connection.execute("PRAGMA table_info(market_notifications)")}:
            connection.execute("ALTER TABLE market_notifications ADD COLUMN direction INTEGER NOT NULL DEFAULT 0")
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS snapshots (
                cutoff TEXT, symbol TEXT, at TEXT, buy INTEGER, sell INTEGER,
                value INTEGER, price REAL, room INTEGER, board TEXT,
                segment TEXT, room_at TEXT,
                whale_val INTEGER DEFAULT 0,
                buy_active INTEGER DEFAULT 0,
                sell_active INTEGER DEFAULT 0,
                obi REAL DEFAULT 0.0,
                tw_obi REAL DEFAULT 0.0,
                micro_price REAL DEFAULT 0.0,
                PRIMARY KEY (cutoff, symbol)
            );
            CREATE TABLE IF NOT EXISTS feed (
                id INTEGER PRIMARY KEY, state TEXT, at TEXT
            );
        """ + SCHEMA)
        for col, col_type in (("whale_val", "INTEGER DEFAULT 0"),
                              ("buy_active", "INTEGER DEFAULT 0"),
                              ("sell_active", "INTEGER DEFAULT 0"),
                              ("obi", "REAL DEFAULT 0.0"),
                              ("tw_obi", "REAL DEFAULT 0.0"),
                              ("micro_price", "REAL DEFAULT 0.0")):
            try:
                connection.execute(f"ALTER TABLE snapshots ADD COLUMN {col} {col_type}")
            except sqlite3.OperationalError:
                pass
        connection.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_sym_at ON snapshots(symbol, at)")
        connection.execute("CREATE INDEX IF NOT EXISTS idx_snapshots_board_cutoff ON snapshots(board, cutoff)")
        with connection:
            yield connection
    finally:
        connection.close()


def save_batch(connection, samples):
    cols = {r["name"] for r in connection.execute("PRAGMA table_info(snapshots)").fetchall()}
    if "tw_obi" in cols:
        connection.executemany(
            """INSERT INTO snapshots (cutoff, symbol, at, buy, sell, value, price, room, board, segment, room_at,
                                     whale_val, buy_active, sell_active, obi, tw_obi, micro_price)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(cutoff, symbol) DO UPDATE SET
                 at=excluded.at, buy=excluded.buy, sell=excluded.sell, value=excluded.value,
                 price=excluded.price, room=excluded.room, board=excluded.board,
                 segment=excluded.segment, room_at=excluded.room_at,
                 whale_val=excluded.whale_val, buy_active=excluded.buy_active, sell_active=excluded.sell_active,
                 obi=excluded.obi, tw_obi=excluded.tw_obi, micro_price=excluded.micro_price
               WHERE excluded.at >= snapshots.at""",
            ((cutoff.isoformat(), s.symbol, s.at.isoformat(), s.buy, s.sell, s.value,
              s.price, s.room, s.board, s.segment, s.room_at.isoformat() if s.room_at else None,
              getattr(s, "whale_val", 0), getattr(s, "buy_active", 0), getattr(s, "sell_active", 0),
              getattr(s, "obi", 0.0), getattr(s, "tw_obi", 0.0), getattr(s, "micro_price", 0.0))
             for cutoff, s in samples),
        )
    elif "whale_val" in cols:
        connection.executemany(
            """INSERT INTO snapshots (cutoff, symbol, at, buy, sell, value, price, room, board, segment, room_at, whale_val, buy_active, sell_active, obi)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(cutoff, symbol) DO UPDATE SET
                 at=excluded.at, buy=excluded.buy, sell=excluded.sell, value=excluded.value,
                 price=excluded.price, room=excluded.room, board=excluded.board,
                 segment=excluded.segment, room_at=excluded.room_at,
                 whale_val=excluded.whale_val, buy_active=excluded.buy_active, sell_active=excluded.sell_active,
                 obi=excluded.obi
               WHERE excluded.at >= snapshots.at""",
            ((cutoff.isoformat(), s.symbol, s.at.isoformat(), s.buy, s.sell, s.value,
              s.price, s.room, s.board, s.segment, s.room_at.isoformat() if s.room_at else None,
              getattr(s, "whale_val", 0), getattr(s, "buy_active", 0), getattr(s, "sell_active", 0), getattr(s, "obi", 0.0))
             for cutoff, s in samples),
        )
    else:
        connection.executemany(
            """INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(cutoff, symbol) DO UPDATE SET
                 at=excluded.at, buy=excluded.buy, sell=excluded.sell, value=excluded.value,
                 price=excluded.price, room=excluded.room, board=excluded.board,
                 segment=excluded.segment, room_at=excluded.room_at
               WHERE excluded.at >= snapshots.at""",
            ((cutoff.isoformat(), s.symbol, s.at.isoformat(), s.buy, s.sell, s.value,
              s.price, s.room, s.board, s.segment, s.room_at.isoformat() if s.room_at else None)
             for cutoff, s in samples),
        )


def session_times(day, board="HOSE"):
    for opening, closing in BLOCKS[board]:
        start = datetime.combine(day, opening, VN)
        close = datetime.combine(day, closing, VN)
        while start < close:
            end = start + timedelta(minutes=MINUTES)
            yield opening, start, end
            start = end


def flow_windows(snapshots, as_of=None):
    groups = defaultdict(list)
    for snapshot in snapshots:
        groups[snapshot.at.date(), snapshot.symbol, snapshot.board].append(snapshot)
    rows = []
    for (day, symbol, board), series in groups.items():
        series.sort(key=lambda snapshot: snapshot.at)
        times = [snapshot.at for snapshot in series]
        streak = 0
        previous_sign = 0
        previous_block = None
        cum_buy = 0
        cum_sell = 0
        cum_net = 0
        cum_val = 0
        cum_delta = 0
        cum_whale = 0
        for block, start, end in session_times(day, board):
            if as_of is not None and end > as_of:
                break
            if block != previous_block:
                streak = previous_sign = 0
            previous_block = block
            left = bisect_right(times, start) - 1
            right = bisect_right(times, end) - 1
            min_start = start - MAX_AGE
            if start.time() == time(13):
                min_start = datetime.combine(day, time(11, 30), VN) - MAX_AGE
            if left < 0 or right <= left or times[left] < min_start or end - times[right] > MAX_AGE:
                streak = previous_sign = 0
                continue
            before, after = series[left], series[right]
            if not all(isinstance(sample.price, (int, float)) and isfinite(sample.price) and sample.price > 0
                       for sample in (before, after)):
                streak = previous_sign = 0
                continue
            # A reset or out-of-order cumulative packet breaks this window.
            if any(
                later.segment != earlier.segment or later.buy < earlier.buy
                or later.sell < earlier.sell or later.value < earlier.value
                for earlier, later in zip(series[left:right], series[left + 1:right + 1])
            ):
                streak = previous_sign = 0
                continue
            buy, sell = after.buy - before.buy, after.sell - before.sell
            value = after.value - before.value
            if value <= 0 or buy > value or sell > value:
                streak = previous_sign = 0
                continue
            net = buy - sell
            cum_buy += buy
            cum_sell += sell
            cum_net += net
            cum_val += value

            whale_val = max(0, getattr(after, "whale_val", 0) - getattr(before, "whale_val", 0))
            buy_active = max(0, getattr(after, "buy_active", 0) - getattr(before, "buy_active", 0))
            sell_active = max(0, getattr(after, "sell_active", 0) - getattr(before, "sell_active", 0))
            delta = buy_active - sell_active
            cum_delta += delta
            cum_whale += whale_val
            fpr = (buy + sell) / value if value > 0 else 0.0
            whale_ratio = min(1.0, whale_val / value) if value > 0 else 0.0
            obi = getattr(after, "obi", 0.0)
            tw_obi = getattr(after, "tw_obi", 0.0) or obi
            micro_price = getattr(after, "micro_price", 0.0) or after.price

            sign = (net > 0) - (net < 0)
            streak = (streak + 1 if sign == previous_sign else 1) if sign else 0
            previous_sign = sign
            rows.append({
                "day": day.isoformat(), "slot": end.strftime("%H:%M"), "symbol": symbol,
                "board": board,
                "buy": buy, "sell": sell, "net": net, "value": value, "ratio": net / value,
                "cum_buy": cum_buy, "cum_sell": cum_sell, "cum_net": cum_net, "cum_value": cum_val,
                "cum_ratio": cum_net / cum_val if cum_val > 0 else 0.0,
                "whale_val": whale_val, "whale_ratio": whale_ratio, "cum_whale": cum_whale,
                "buy_active": buy_active, "sell_active": sell_active,
                "delta": delta, "cum_delta": cum_delta, "obi": obi, "tw_obi": tw_obi,
                "micro_price": micro_price, "fpr": fpr,
                "price_return": after.price / before.price - 1, "streak": streak,
                "price": after.price, "segment": after.segment,
                "room": after.room, "observed": after.at.isoformat(),
            })
    return sorted(rows, key=lambda row: (row["day"], row["slot"], row["symbol"]))


def percentile(ordered, fraction):
    index = fraction * (len(ordered) - 1)
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (index - lower) * (ordered[upper] - ordered[lower])


def annotate(rows):
    """Use only the same symbol/slot in preceding sessions."""
    history = defaultdict(list)
    for row in rows:
        previous = history[row.get("board"), row["symbol"], row["slot"]]
        window = previous[-HISTORY_SESSIONS:]
        row.update(history=len(window), rule=None, severity=None, relative_value=None, ai=None)
        if len(window) >= MIN_HISTORY:
            ratios = sorted(prior["ratio"] for prior in window)
            low, high = percentile(ratios, RULE_LOW_Q), percentile(ratios, RULE_HIGH_Q)
            ratio = row["ratio"]
            row["rule"] = ratio < low or ratio > high
            row["severity"] = abs(ratio - median(ratios)) / max(high - low, MIN_SPREAD)
            row["relative_value"] = row["value"] / median(prior["value"] for prior in window)
            row["low"], row["high"] = low, high
        previous.append(row)
    return rows


def demo_snapshots(seeds=()):
    """Deterministic synthetic series. Dates and amounts are illustrative."""
    rng = random.Random(185)
    start = date(2025, 9, 1)
    for offset in range(50):
        day = start + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        instruments = seeds or [("HOSE", symbol, None, None, None, 26000 + index * 3150)
                                for index, symbol in enumerate(SYMBOLS)]
        for index, (board, symbol, turnover, daily_buy, daily_sell, price) in enumerate(instruments):
            buy = sell = value = 0
            whale_val = buy_active = sell_active = 0
            obi = 0.0
            last_block = None
            windows = list(session_times(day, board))
            room = None if seeds else 1_250_000
            for block, opening, end in windows:
                if block != last_block:
                    yield Snapshot(symbol, opening, buy, sell, value, price, room, board,
                                   whale_val=whale_val, buy_active=buy_active, sell_active=sell_active, obi=obi)
                    last_block = block
                if seeds:
                    traded = max(1, int(turnover * rng.uniform(.45, 1.55) / len(windows)))
                    buy += min(traded, int(traded * daily_buy / turnover * rng.uniform(.35, 1.65)))
                    sell += min(traded, int(traded * daily_sell / turnover * rng.uniform(.35, 1.65)))
                    whale_pct = rng.uniform(0.18, 0.42)
                    whale_val += int(traded * whale_pct)
                    active_bias = 0.5 + (0.1 if buy > sell else -0.1)
                    shares = max(1, traded / max(1, price))
                    buy_active += int(shares * rng.uniform(active_bias * 0.8, active_bias * 1.2))
                    sell_active += int(shares * rng.uniform((1 - active_bias) * 0.8, (1 - active_bias) * 1.2))
                    obi = round(max(-1.0, min(1.0, rng.uniform(-0.3, 0.3) + (0.2 if buy > sell else -0.2))), 2)
                else:
                    traded = int(rng.uniform(11, 48) * 1e9 * (1 + index / 15))
                    net = rng.gauss(.013, .046)
                    is_injected = (offset == 49 and symbol in DEMO_INJECTIONS and end.hour >= 13)
                    if is_injected:
                        net += DEMO_INJECTIONS[symbol]
                    gross = abs(net) + rng.uniform(.04, .18)
                    buy += int(traded * (gross + net) / 2)
                    sell += int(traded * (gross - net) / 2)
                    room = 1_250_000 - index * 1100

                    # Order flow simulation:
                    whale_pct = rng.uniform(0.18, 0.42)
                    if is_injected:
                        whale_pct = min(0.85, whale_pct + 0.35)
                    whale_val += int(traded * whale_pct)
                    active_bias = 0.5 + (0.18 if net > 0 else -0.18 if net < 0 else 0)
                    shares = max(1, traded / max(1, price))
                    buy_active += int(shares * rng.uniform(active_bias * 0.85, active_bias * 1.15))
                    sell_active += int(shares * rng.uniform((1 - active_bias) * 0.85, (1 - active_bias) * 1.15))
                    obi = round(max(-1.0, min(1.0, rng.uniform(-0.3, 0.3) + (0.3 if net > 0 else -0.3))), 2)

                value += traded
                price *= 1 + rng.gauss(0, .002)
                yield Snapshot(symbol, end, buy, sell, value, price, room, board,
                               whale_val=whale_val, buy_active=buy_active, sell_active=sell_active, obi=obi)


def stored_snapshots(connection, earliest=None):
    # 110 calendar days comfortably covers the 60-session reference in normal use.
    latest = connection.execute("SELECT MAX(cutoff) FROM snapshots").fetchone()[0]
    if latest is None:
        return []
    cutoff = earliest or (datetime.fromisoformat(latest) - timedelta(days=110)).date().isoformat()
    cols = {r["name"] for r in connection.execute("PRAGMA table_info(snapshots)").fetchall()}
    has_ext = "whale_val" in cols
    has_tw = "tw_obi" in cols
    return [
        Snapshot(
            row["symbol"], datetime.fromisoformat(row["at"]), row["buy"], row["sell"],
            row["value"], row["price"], row["room"], row["board"], row["segment"],
            whale_val=row["whale_val"] if has_ext and row["whale_val"] is not None else 0,
            buy_active=row["buy_active"] if has_ext and row["buy_active"] is not None else 0,
            sell_active=row["sell_active"] if has_ext and row["sell_active"] is not None else 0,
            obi=row["obi"] if has_ext else None,
            tw_obi=row["tw_obi"] if has_tw and row["tw_obi"] is not None else 0.0,
            micro_price=row["micro_price"] if has_tw and row["micro_price"] is not None else 0.0,
        )
        for row in connection.execute(
            "SELECT * FROM snapshots WHERE cutoff >= ? AND substr(cutoff, 12, 5) <> '15:05' ORDER BY at",
            (cutoff,),
        )
    ]

