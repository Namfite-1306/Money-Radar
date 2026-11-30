"""Price response, event study and sourced market context."""
from bisect import bisect_right
from collections import defaultdict
from datetime import date
import json
from math import isfinite
from statistics import mean
from urllib.parse import urlsplit

from config import (DIVERGENCE_MOVE, DIVERGENCE_RATIO, DIVERGENCE_WHALE_RATIO, FLAT_MOVE,
                    LARGE_DEAL, LARGE_SHARE, ROOM_CRITICAL, ROOM_LOW, STRONG_NET, STRONG_RATIO)
from radar import ROOT, CLOSE
from market_store import BENCHMARKS
from events import is_event

HORIZONS = ("15m", "close", "t3")
CONTEXT_FILE = ROOT / "data" / "market-context.json"


def positive_price(value):
    try:
        price = float(value)
        return price if price > 0 and isfinite(price) else None
    except (TypeError, ValueError):
        return None


def context_data(path=CONTEXT_FILE):
    if not path.is_file():
        path = ROOT / "market-context.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    result = {}
    for key, date_field in (("etf", "day"), ("holdings", "as_of")):
        entries = []
        for row in data.get(key, []):
            date.fromisoformat(row[date_field])
            url = urlsplit(row["source"])
            if url.scheme != "https" or not url.hostname or not row["name"].strip():
                raise ValueError("Mỗi công bố cần tên và URL HTTPS.")
            if key == "holdings":
                for field in ("portfolio_pct", "ownership_pct"):
                    if row.get(field) is not None and not 0 <= float(row[field]) <= 100:
                        raise ValueError("Tỷ trọng phải nằm trong khoảng 0–100%.")
                if not row["symbol"].isalnum():
                    raise ValueError("Mã cổ phiếu không hợp lệ.")
            entries.append(row)
        result[key] = entries
    return result


def price_response(row):
    change = row["price_return"]
    side = "Mua ròng" if row["net"] > 0 else "Bán ròng"
    if not row["net"]:
        return "Dòng tiền cân bằng"
    reaction = "giá đi ngang" if abs(change) < FLAT_MOVE else "giá tăng" if change > 0 else "giá giảm"
    return side + " · " + reaction


def divergence_signal(row):
    ratio = row.get("ratio", 0)
    price_return = row.get("price_return", 0)
    net = row.get("net", 0)
    whale_ratio = row.get("whale_ratio", 0)
    delta = row.get("delta", 0)

    # 1. Hấp thụ gom hàng: Ngoại mua mạnh khi giá giảm, hoặc Cá mập khớp chủ động gom khi giá đè giảm
    if (net > 0 and ratio >= DIVERGENCE_RATIO and price_return <= -DIVERGENCE_MOVE) or \
       (delta > 0 and whale_ratio >= DIVERGENCE_WHALE_RATIO and price_return <= -DIVERGENCE_MOVE):
        return "BULLISH_ABSORPTION"

    # 2. Phân phối kéo xả: Ngoại xả mạnh khi giá tăng, hoặc Cá mập nện bán chủ động khi giá kéo xanh
    if (net < 0 and ratio <= -DIVERGENCE_RATIO and price_return >= DIVERGENCE_MOVE) or \
       (delta < 0 and whale_ratio >= DIVERGENCE_WHALE_RATIO and price_return >= DIVERGENCE_MOVE):
        return "BEARISH_DISTRIBUTION"

    return None


def confluence_signal(row):
    """Triple-confluence detection (Siêu gom):
    1. Foreign flow positive: net >= 500M and ratio >= 0.15
    2. Whale order flow dominant: whale_ratio >= 0.35
    3. Active buying & book imbalance positive: delta > 0 and (obi or 0) >= 0.10
    """
    net = row.get("net", 0) or 0
    ratio = row.get("ratio", 0) or 0
    whale_ratio = row.get("whale_ratio", 0) or 0
    delta = row.get("delta", 0) or 0
    obi = row.get("obi", 0) or 0.0

    if net >= 500_000_000 and ratio >= 0.15 and whale_ratio >= 0.35 and delta > 0 and obi >= 0.10:
        return "TRIPLE_CONFLUENCE"
    return None


def market_dip_absorption(rows, benchmark_change):
    """Scan for resilient outperforming stocks during market dips (benchmark_change <= -0.003):
    Stocks that have positive CVD (delta > 0) and positive foreign flow (net > 0).
    """
    if benchmark_change is None or benchmark_change > -0.003:
        return []
    candidates = []
    for r in rows:
        if r.get("delta", 0) > 0 and r.get("net", 0) > 0 and r.get("whale_ratio", 0) >= 0.20:
            candidates.append(r)
    return sorted(candidates, key=lambda x: -(x.get("delta", 0) * (x.get("price", 1))))


def room_status(row):
    room = row.get("room")
    if room is None:
        return None
    if room < ROOM_CRITICAL:
        return "CRITICAL"
    if room < ROOM_LOW:
        return "LOW"
    return "AMPLE"


def strong(row):
    return abs(row["ratio"]) >= STRONG_RATIO and abs(row["net"]) >= STRONG_NET


def enrich(connection, rows, context, simulated=False):
    from trading_calendar import load, nth_after
    calendar = load(connection) if not simulated else None
    by_window = {(r["day"], r["board"], r["symbol"], r["slot"]): r for r in rows}
    closes, deals = {}, {}
    market_days = defaultdict(set)
    if simulated:
        for r in rows:
            key = r["day"], r["board"], r["symbol"]
            closes[key] = r["price"]
            market_days[r["board"]].add(r["day"])
    else:
        for board, index in BENCHMARKS.items():
            market_days[board].update(r[0] for r in connection.execute(
                "SELECT day FROM index_daily WHERE code = ?", (index,)
            ))
        for r in connection.execute("SELECT day, board, symbol, matched_value, payload FROM daily_summaries"):
            market_days[r["board"]].add(r["day"])
            raw = json.loads(r["payload"])
            key = r["day"], r["board"], r["symbol"]
            closes[key] = positive_price(raw.get("close"))
            deal = positive_price(raw.get("totalDealValue"))
            matched = r["matched_value"]
            if deal is not None and (deal >= LARGE_DEAL or (
                    matched is not None and deal / (deal + matched) >= LARGE_SHARE)):
                deals[key] = deal
        for r in connection.execute("SELECT day, board, symbol, payload FROM stream_events WHERE kind = 'put'"):
            key = r["day"], r["board"], r["symbol"]
            value = positive_price(json.loads(r["payload"]).get("tv"))
            if value is not None and value >= LARGE_DEAL:
                deals[key] = max(deals.get(key, 0), value)
    etf_by_day = defaultdict(list)
    for event in context["etf"]:
        etf_by_day[event["day"]].append(event)
    sessions = {board: sorted(days) for board, days in market_days.items()}
    if not simulated:
        for r in rows:
            key = r["board"], r["day"]
            calendar[key] = "conflict" if calendar.get(key) in {"closed", "conflict"} else "open"

    for row in rows:
        day, board, symbol, slot = (row[k] for k in ("day", "board", "symbol", "slot"))
        key = day, board, symbol
        minutes = int(slot[:2]) * 60 + int(slot[3:]) + 15
        next_slot = f"{minutes // 60:02d}:{minutes % 60:02d}"
        following = by_window.get((*key, next_slot))
        if following and following.get("segment") != row.get("segment"):
            following = None
        board_days = sessions.get(board, [])
        third = bisect_right(board_days, day) + 2
        third_day = (board_days[third] if third < len(board_days) else None) if simulated else nth_after(calendar, board, day)[0]
        prices = {
            "15m": following.get("price") if following else None,
            "close": closes.get(key),
            "t3": closes.get((third_day, board, symbol)) if third_day else None,
        }
        row["returns"] = {h: price / row["price"] - 1 if price else None for h, price in prices.items()}
        row["return_as_of"] = {
            "15m": day + "T" + next_slot if following else None,
            "close": day + "T" + CLOSE[board].strftime("%H:%M") if prices["close"] else None,
            "t3": third_day + "T" + CLOSE[board].strftime("%H:%M") if prices["t3"] else None,
        }
        row["reaction"] = price_response(row)
        row["divergence"] = divergence_signal(row)
        row["confluence"] = confluence_signal(row)
        row["room_status"] = room_status(row)
        row["strong"] = strong(row)
        events = [] if simulated else [
            event for event in etf_by_day[day]
            if (not event.get("symbols") or symbol in event["symbols"])
            and (not event.get("board") or board == event["board"])
        ]
        row["etf"] = [{"name": event["name"], "source": event["source"]} for event in events]
        row["deal"] = deals.get(key)


def comparison(rows, day, exclude_noise):
    groups = defaultdict(list)
    for row in rows:
        if not exclude_noise or not (row["etf"] or row["deal"]):
            groups[(row["board"], row["symbol"], row["slot"])].append(row)
    result = {}
    for horizon in HORIZONS:
        alerts, controls = [], []
        for group in groups.values():
            baseline = [r["returns"][horizon] for r in group
                        if r["day"] < day and r["rule"] is False and not is_event(r)
                        and (r.get("return_as_of", {}).get(horizon) or "9999")[:10] < day
                        and r["returns"][horizon] is not None]
            if baseline:
                for r in group:
                    value = r["returns"][horizon]
                    if r["day"] == day and is_event(r) and value is not None:
                        alerts.append(value)
                        controls.append(mean(baseline))
        result[horizon] = {"n": len(alerts), "alert": mean(alerts) if alerts else None,
                           "control": mean(controls) if controls else None}
    return result


def holdings_for(context, symbol):
    latest = {}
    for row in sorted(context["holdings"], key=lambda item: item["as_of"]):
        latest[row["name"], row["symbol"]] = row
    return [{**row, "others": sorted(
        (other for (owner, ticker), other in latest.items()
         if owner == name and ticker != symbol and other["as_of"] == row["as_of"]
         and other.get("portfolio_pct") is not None),
        key=lambda other: -float(other["portfolio_pct"]),
    )[:5]} for (name, ticker), row in latest.items() if ticker == symbol]
