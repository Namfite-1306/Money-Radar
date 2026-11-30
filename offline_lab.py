"""Deterministic wire-format fixtures and load tests in temporary databases.

python offline_lab.py --symbols 1500 --json data/offline-lab-report.json
Never reads credentials, calls a service, or sends a notification.
"""
import argparse
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from threading import Thread, Lock
from time import perf_counter
import tracemalloc

from collect_ssi import Feed
from market_events import process, evaluate, summary
from market_monitor import stored_windows, view
from market_store import save_catalog, save_indexes
from radar import VN, database, console_utf8

INSTRUMENTS = {"SSI": "HOSE", "PVS": "HNX", "ACV": "UPCOM", "HPG": "HOSE"}
SCENARIOS = {"SSI": "buy", "PVS": "sell", "ACV": "flat", "HPG": "reversal"}
DEMO_DAY = "2025-10-20"


def business_days(end, count):
    values = []
    while len(values) < count:
        if end.weekday() < 5:
            values.append(end)
        end -= timedelta(days=1)
    return sorted(values)


def frame(symbol, at, price, quantity, volume):
    return {"topic": "trade."+symbol, "data": {"s": symbol,
        "t": at.strftime("%Y/%m/%d %H:%M:%S"), "p": price, "q": quantity, "v": volume}}


def fixture(path, day=DEMO_DAY):
    """Exercise Feed -> samples -> archive -> events -> pending and mature outcomes."""
    selected = date.fromisoformat(day)
    if selected.weekday() >= 5:
        raise ValueError("Synthetic session must be a weekday")
    store = lambda: database(path)
    with store() as db:
        save_catalog(db, day, {board: [{"symbol": s, "stockType": "Stock", "symbolNameVi": "Mô phỏng "+s}
            for s, b in INSTRUMENTS.items() if b == board] for board in set(INSTRUMENTS.values())})
        save_indexes(db, business_days(selected, 21)[0].isoformat(),
            {"VN30":("HOSE","VN30 mô phỏng"), "HNX30":("HNX","HNX30 mô phỏng")},
            {"VN30":{("HOSE","SSI"),("HOSE","HPG")}, "HNX30":{("HNX","PVS")}})
    for current in business_days(selected, 21):
        start = datetime.combine(current, datetime.min.time(), VN).replace(hour=9, minute=15)
        feed = Feed(INSTRUMENTS)
        last_prices = {}
        for symbol, scenario in SCENARIOS.items():
            quantity = 100_000 if current == selected else 1000
            for minute in range(21):
                delta = minute*10
                if scenario == "sell": delta = -delta
                if scenario == "flat": delta = min(minute, 1)*10
                if scenario == "reversal": delta = minute*10 if minute <= 8 else 80-(minute-8)*30
                price = 25000+delta
                feed.ingest(frame(symbol, start+timedelta(minutes=minute), price, quantity, (minute+1)*quantity), current)
                feed.ingest({"topic":"room."+symbol,"data":{"s":symbol,
                    "t":(start+timedelta(minutes=minute)).strftime("%Y/%m/%d %H:%M:%S"),
                    "bv":(minute+1)*quantity*price*.3,"sv":(minute+1)*quantity*price*.1,"cr":10000000}}, current)
                last_prices[symbol] = price
        feed.flush("receiving", store)
        with store() as db:
            for symbol, board in INSTRUMENTS.items():
                db.execute("INSERT OR REPLACE INTO daily_summaries VALUES (?,?,?,?,?,?,?)",
                    (current.isoformat(), board, symbol, 0, 0, 100_000_000_000,
                     json.dumps({"close": last_prices[symbol], "totalMatchValue": 100_000_000_000,
                                 "synthetic": True})))
    detection = datetime.combine(selected, datetime.min.time(), VN).replace(hour=9, minute=35)
    first = process(detection, store, rebuild=True, source="synthetic")
    repeat = process(detection, store, source="synthetic")
    with store() as db:
        pending = summary(db, day, source="synthetic")
        following = selected
        added = 0
        while added < 3:
            following += timedelta(days=1)
            if following.weekday() >= 5:
                continue
            added += 1
            for symbol, board in INSTRUMENTS.items():
                db.execute("INSERT OR REPLACE INTO session_observations VALUES (?,?, 'synthetic calendar')", (board, following.isoformat()))
                db.execute("INSERT OR REPLACE INTO daily_summaries VALUES (?,?,?,?,?,?,?)",
                    (following.isoformat(), board, symbol, 0, 0, 100_000_000_000,
                     json.dumps({"close": 25500 if symbol in {"SSI", "ACV"} else 24000, "synthetic": True})))
        mature = detection+timedelta(days=7)
        evaluate(db, mature, limit=10000)
        signals = [json.loads(r[0])["window"] for r in db.execute("SELECT evidence FROM market_events WHERE day=? AND source='synthetic'", (day,))]
        checks = {
            "buy": any(r["symbol"] == "SSI" and r["pressure"] > 1e9 for r in signals),
            "sell": any(r["symbol"] == "PVS" and r["pressure"] < -1e9 for r in signals),
            "buy_without_price_followthrough": any(r["symbol"] == "ACV" and r["pressure"] > 1e9 and abs(r["price_return"]) < .002 for r in signals),
            "reversal": all(any(r["symbol"] == "HPG" and r["pressure"]*side > 1e9 for r in signals) for side in [-1, 1]),
            "no_ssi_events": summary(db)["events"] == 0,
            "no_notifications": db.execute("SELECT count(*) FROM market_notifications").fetchone()[0] == 0,
        }
        complete = summary(db, day, source="synthetic")
    checks["restart_idempotent"] = repeat["new_events"] == 0
    return {"source": "synthetic", "day": day, "first_run": first,
            "checks": checks, "at_detection": pending, "after_maturity": complete}


_demo_lock = Lock()
_demo_directory = None


def demo_store():
    """One fixed scenario shared by monitor, report, dossier and evaluation per process."""
    global _demo_directory
    with _demo_lock:
        if _demo_directory is None:
            directory = TemporaryDirectory(prefix="radar-demo-")
            try:
                fixture(Path(directory.name)/"synthetic.sqlite3")
            except Exception:
                directory.cleanup()
                raise
            _demo_directory = directory
        path = Path(_demo_directory.name)/"synthetic.sqlite3"
    return database(path)


def demo_days(db):
    return [r[0] for r in db.execute("SELECT DISTINCT day FROM market_windows ORDER BY day DESC")]


def demo_windows(db, day, symbol=None):
    as_of = datetime.fromisoformat(day+"T09:35:00").replace(tzinfo=VN)
    return stored_windows(db, as_of, day, symbol)


def demo_summary(day=None, board=None, symbol=None, scope="ALL", members=None, unit="episode"):
    with demo_store() as db:
        result = summary(db, day, board, symbol, source="synthetic", scope=scope, members=members, unit=unit)
    result.update(source="demo", provenance="synthetic", evaluation_at="sau khi các mốc mô phỏng đã đến hạn")
    return result


def load_test(count=1500, burst=True, minutes=21):
    """Measured capacity for this synthetic workload, not a production throughput claim."""
    with TemporaryDirectory(prefix="radar-load-") as directory:
        path = Path(directory)/"load.sqlite3"
        store = lambda: database(path)
        start = datetime(2025,10,20,9,15,tzinfo=VN)
        symbols = {"S"+str(i).zfill(5): ["HOSE", "HNX", "UPCOM"][i % 3] for i in range(count)}
        with store() as db:
            save_catalog(db, start.date().isoformat(), {b: [{"symbol": s, "stockType": "Stock"}
                for s, board in symbols.items() if board == b] for b in ["HOSE", "HNX", "UPCOM"]})
        tracemalloc.start()
        timings = {}; errors = []
        t = perf_counter(); feed = Feed(symbols)
        for minute in range(minutes):
            for index, symbol in enumerate(symbols):
                quantity = 100000 if burst and index % 20 == 0 else 1000
                feed.ingest(frame(symbol, start+timedelta(minutes=minute), 25000+minute*10, quantity, (minute+1)*quantity), start.date())
            if minute % 10 == 9:
                feed.flush("receiving", store)
        feed.flush("receiving", store)
        timings["ingest_and_flush_s"] = perf_counter()-t

        def writer():
            try:
                for i in range(10):
                    stamp = (start+timedelta(minutes=30, seconds=i)).isoformat()
                    with store() as db:
                        db.execute("INSERT OR IGNORE INTO stream_events VALUES (?, 'HOSE', 'PROBE', 'trade', ?, '{}')", (start.date().isoformat(), stamp))
            except Exception as error:
                errors.append(type(error).__name__)

        thread = Thread(target=writer); thread.start()
        t = perf_counter(); detected = process(start+timedelta(minutes=minutes), store, source="synthetic")
        timings["detector_s"] = perf_counter()-t
        thread.join(timeout=15)
        t = perf_counter()
        with store() as db:
            rows = stored_windows(db, start+timedelta(minutes=minutes))
            result = view(db, rows, start.date().isoformat(), "demo")
            timings["monitor_assembly_s"] = perf_counter()-t
            valid = len(result["stocks"])
            t = perf_counter(); summary(db, source="synthetic"); timings["evaluation_read_s"] = perf_counter()-t
        _, peak = tracemalloc.get_traced_memory(); tracemalloc.stop()
        return {"symbols": count, "minutes": minutes, "ticks": count*minutes, "valid_symbols": valid, "timings": timings,
            "python_traced_peak_mb": round(peak/1024**2, 2), "database_mb": round(path.stat().st_size/1024**2, 2),
            "writer_errors": errors, "writer_finished": not thread.is_alive(),
            "new_events": detected["new_events"], "evaluated_in_first_batch": detected["evaluated"],
            "detector_within_45s": timings["detector_s"] < 45,
            "passed": valid == count and not errors and not thread.is_alive() and timings["detector_s"] < 45,
            "limits": str(minutes)+" phút buổi sáng, 1 tick/mã/phút, ghi mỗi 10 phút, 5% mã có giao dịch lớn; 10 lượt ghi đồng thời. Chưa mô phỏng lưu lượng từng giao dịch thực, mất mạng hay toàn phiên. Bộ nhớ Python không gồm native SQLite. Đánh giá 500 hồ sơ/lượt."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", type=int, default=0)
    parser.add_argument("--minutes", type=int, default=21)
    parser.add_argument("--json")
    args = parser.parse_args()
    if not 0 <= args.symbols <= 5000: parser.error("symbols must be 0..5000")
    if not 6 <= args.minutes <= 120: parser.error("minutes must be 6..120")
    console_utf8()
    with TemporaryDirectory(prefix="radar-scenarios-") as directory:
        report = fixture(Path(directory)/"scenarios.sqlite3")
    report["python"] = platform.python_version()
    report["tested_at"] = datetime.now(VN).isoformat()
    if args.symbols: report["load"] = load_test(args.symbols, minutes=args.minutes)
    if args.json:
        out = Path(args.json); out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return not (all(report["checks"].values()) and report.get("load", {}).get("passed", True))


if __name__ == "__main__":
    raise SystemExit(main())
