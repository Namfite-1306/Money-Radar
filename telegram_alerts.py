"""Send a digest of strong live SSI windows to the configured Telegram chat."""
import json
import logging
import os
import re
from datetime import datetime, timedelta
from urllib.request import Request, build_opener

from analysis_tools import confluence_signal, divergence_signal, price_response, room_status
from radar import VN, database, flow_windows, stored_snapshots
from ssi import NoRedirect


def settings():
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) and re.fullmatch(r"-?[0-9]+|@[A-Za-z0-9_]+", chat):
        return token, chat
    return None


def alert_criteria():
    try:
        min_net = float(os.getenv("TELEGRAM_MIN_NET", "1000000000"))
    except ValueError:
        min_net = 1_000_000_000
    try:
        min_ratio = float(os.getenv("TELEGRAM_MIN_RATIO", "0.20"))
    except ValueError:
        min_ratio = 0.20
    symbols = {s.strip().upper() for s in os.getenv("TELEGRAM_SYMBOLS", "").split(",") if s.strip()}
    allow_divergence = os.getenv("TELEGRAM_ALERT_DIVERGENCE", "1").strip().lower() not in {"0", "false", "no"}
    return min_net, min_ratio, symbols, allow_divergence


def send(token, chat, message):
    url = "https://api.telegram.org/bot" + token + "/sendMessage"
    body = json.dumps({"chat_id": chat, "text": message}).encode()
    request = Request(url, data=body, headers={"Content-Type": "application/json"})
    with build_opener(NoRedirect()).open(request, timeout=10) as response:
        if not json.load(response).get("ok"):
            raise ValueError("Telegram rejected notification")


def public_link():
    """Dashboard address for the message footer, only when RADAR_PUBLIC_URL is a plain HTTPS URL."""
    link = os.getenv("RADAR_PUBLIC_URL", "").strip()
    return "Mở radar: " + link if re.fullmatch(r"https://[A-Za-z0-9.-]+(/[^\s]*)?", link) else None


def dispatch_foreign(config, now=None):
    now = now or datetime.now(VN)
    if now.weekday() >= 5 or not (9 <= now.hour <= 15):
        return
    day = now.date().isoformat()
    since = (now - timedelta(minutes=5)).strftime("%H:%M")
    min_net, min_ratio, symbols_filter, allow_div = alert_criteria()

    with database() as connection:
        snapshots = stored_snapshots(connection, earliest=day)
        sent = {(r["board"], r["symbol"], r["slot"]) for r in connection.execute(
            "SELECT board, symbol, slot FROM telegram_sent WHERE day = ?", (day,)
        )}
    windows = flow_windows(snapshots, as_of=now)
    candidates = []
    for r in windows:
        if r["day"] != day or r["slot"] < since:
            continue
        if (r["board"], r["symbol"], r["slot"]) in sent:
            continue
        if symbols_filter and r["symbol"] not in symbols_filter:
            continue
        r["divergence"] = divergence_signal(r)
        r["confluence"] = confluence_signal(r)
        r["room_status"] = room_status(r)
        is_strong = abs(r["net"]) >= min_net and abs(r["ratio"]) >= min_ratio
        is_div = allow_div and (r["divergence"] or r["confluence"]) and abs(r["net"]) >= (min_net / 2)
        if is_strong or is_div:
            candidates.append(r)

    candidates.sort(key=lambda r: -abs(r["net"]))
    if not candidates:
        return
    batch = candidates[:15]
    lines = [f"Radar SSI · {day} · Cảnh báo dòng tiền ngoại"]
    for row in batch:
        tags = []
        if row.get("confluence") == "TRIPLE_CONFLUENCE":
            tags.append("🌟 [Siêu gom]")
        elif row.get("divergence") == "BULLISH_ABSORPTION":
            tags.append("🟢 [Hấp thụ]")
        elif row.get("divergence") == "BEARISH_DISTRIBUTION":
            tags.append("🔴 [Phân phối]")
        if row.get("room_status") == "CRITICAL":
            tags.append("⚠️ [Cạn room]")
        tag_str = (" " + " ".join(tags)) if tags else ""

        cum_str = f" · LK: {row['cum_net']/1e9:+.2f} tỷ ₫" if "cum_net" in row else ""
        of_tags = []
        if row.get("whale_ratio", 0) >= 0.4:
            of_tags.append(f"🐋 Cá voi {row['whale_ratio']:.0%}")
        if row.get("delta") and abs(row["delta"]) >= 50_000:
            of_tags.append(f"CVD {row['delta']:+d}")
        if row.get("obi") and abs(row["obi"]) >= 0.2:
            of_tags.append(f"OBI {row['obi']:+.0%}")
        of_str = (" · " + " ".join(of_tags)) if of_tags else ""
        lines.append(f"{row['slot']} {row['symbol']} ({row['board']}){tag_str} · {row['net']/1e9:+.2f} tỷ đồng "
                     f"({row['ratio']:+.1%}){cum_str}{of_str} · {price_response(row)} ({row['price_return']:+.2%})")
    if public_link():
        lines.append(public_link())
    try:
        send(*config, "\n".join(lines))
    except (OSError, ValueError) as error:
        logging.warning("Telegram chưa gửi được (%s).", type(error).__name__)
        return
    with database() as connection:
        connection.executemany("INSERT OR IGNORE INTO telegram_sent VALUES (?, ?, ?, ?)",
                               ((day, r["board"], r["symbol"], r["slot"]) for r in batch))


def foreign_alerts_enabled():
    """The foreign-flow digest is the older stream; it stays off unless TELEGRAM_FOREIGN_ALERTS=1."""
    return os.getenv("TELEGRAM_FOREIGN_ALERTS", "0").strip().lower() in {"1", "true", "yes"}


def dispatch_all(config, now=None):
    """Owner watchlist alerts (default) plus the optional foreign-flow digest; one failing must not silence the other."""
    streams = [("danh mục", dispatch)]
    if foreign_alerts_enabled():
        streams.insert(0, ("khối ngoại", dispatch_foreign))
    for label, send_alerts in streams:
        try:
            send_alerts(config, now)
        except Exception as error:  # noqa: BLE001 - alerting must never stop the collector
            logging.warning("Cảnh báo Telegram (%s) lỗi (%s).", label, type(error).__name__)


def dispatch(config, now=None):
    """Urgent market-pressure alerts only for the explicitly saved owner watchlist."""
    from config import MONITOR_COOLDOWN
    from market_monitor import VERSION, preferences, stored_windows, urgent
    now = now or datetime.now(VN)
    if now.weekday() >= 5 or not (9 <= now.hour <= 15):
        return
    day = now.date().isoformat()
    with database() as connection:
        prefs = preferences(connection)
        if not prefs["enabled"] or not prefs["symbols"]:
            return
        rows = stored_windows(connection, now)
        sent = {(r["board"], r["symbol"], r["slot"]) for r in connection.execute(
            "SELECT board,symbol,slot FROM market_notifications WHERE day=? AND version=?", (day, VERSION))}
        # Windows overlap (5 minutes, advancing every minute), so one burst would otherwise alert
        # on five consecutive slots. Suppress same-side repeats, but don't hide a later reversal.
        quiet = {(r["board"], r["symbol"]):dict(r) for r in connection.execute(
            "SELECT board,symbol,slot,direction,at FROM market_notifications WHERE day=? AND version=? AND at>=? ORDER BY at",
            (day,VERSION,(now - timedelta(seconds=MONITOR_COOLDOWN)).isoformat()))}
    best = {}
    for row in rows:
        end = datetime.fromisoformat(row["day"] + "T" + row["slot"]).replace(tzinfo=VN)
        if row["day"] != day or not 0 <= (now - end).total_seconds() <= 300:
            continue
        if row["symbol"] not in prefs["symbols"]:
            continue
        previous=quiet.get((row["board"],row["symbol"]))
        side=1 if row["pressure"]>0 else -1
        if previous and (previous["direction"] in (0,side) or row["slot"]<=previous["slot"]):
            continue
        if (row["board"], row["symbol"], row["slot"]) in sent or not urgent(row, prefs):
            continue
        if row["symbol"] not in best or row["slot"] > best[row["symbol"]]["slot"]:
            best[row["symbol"]] = row
    if not best:
        return
    batch = sorted(best.values(), key=lambda r: -abs(r["pressure"]))[:10]
    lines = ["RADAR · CẢNH BÁO DANH MỤC · " + day]
    for r in batch:
        lines.append(f"{r['slot']} {r['symbol']} ({r['board']}) · áp lực {'mua' if r['pressure'] > 0 else 'bán'} "
                     f"{abs(r['pressure']) / 1e9:.2f} tỷ VND · {r['pressure_ratio']:+.1%} GTGD · giá {r['price_return']:+.2%} "
                     f"· phân loại được {r['coverage']:.0%} GTGD")
    lines.append("Ước lượng tick rule toàn thị trường, không phải tiền vào doanh nghiệp. Mở hồ sơ để đối chiếu giá, độ phủ và ngưỡng cảnh báo.")
    if public_link():
        lines.append(public_link())
    # A delivered alert must have durable evidence even if the periodic detector is delayed.
    from market_events import persist
    with database() as connection:
        persist(connection, batch, prefs, now)
    try:
        send(*config, "\n".join(lines))
    except (OSError, ValueError):
        logging.warning("Chưa gửi được cảnh báo danh mục.")
        return
    with database() as connection:
        connection.executemany("INSERT OR IGNORE INTO market_notifications (day,board,symbol,slot,version,at,direction) VALUES (?,?,?,?,?,?,?)",
                               ((day, r["board"], r["symbol"], r["slot"], VERSION, now.isoformat(),1 if r["pressure"]>0 else -1) for r in batch))
