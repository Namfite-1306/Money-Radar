"""Backfill and audit an SSI historical trial without reconstructing missing ticks.

python trial_ssi.py --start 2026-11-23 --end 2026-11-27
Raw public market responses and a resumable manifest stay under ignored data/trials/.
No streaming collector, cloud publisher or notification dispatcher is started.
"""
import argparse
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3

from market_store import payload, record_daily_fetch
from radar import DB, ROOT, VN, console_utf8, database
from ssi import authenticate, credentials
from sync_ssi import LimitedRequests, daily_amounts, sync_catalog


def restore_fetch_times(folder, store=None):
    """Recover original retrieval times from cached SSI responses, without network calls."""
    stamps = {}
    files = 0
    for board in ("HOSE", "HNX", "UPCOM"):
        for path in Path(folder).glob(board+"_*.json"):
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("route") != "data/securitiesSummary" or not saved.get("fetched_at"):
                continue
            fetched = datetime.fromisoformat(saved["fetched_at"])
            if fetched.tzinfo is None: raise ValueError("Cached fetch time has no timezone")
            normalized = fetched.astimezone(VN).isoformat()
            files += 1
            for page in saved.get("responses", []):
                if page.get("code", 200) not in (200, "200"): continue
                for row in page.get("data") or []:
                    day = str(row.get("tradingDate", "")).replace("/", "-")
                    date.fromisoformat(day)
                    symbol = row.get("symbol")
                    if path.stem != board+"_"+str(symbol): continue
                    key = day, board, symbol
                    stamps[key] = max(stamps.get(key, ""), normalized)
    restored = {}
    with (store or database)() as db:
        for (day, board, symbol), stamp in stamps.items():
            if db.execute("SELECT 1 FROM daily_summaries WHERE day=? AND board=? AND symbol=?", (day, board, symbol)).fetchone():
                record_daily_fetch(db, day, stamp)
                restored[day] = max(restored.get(day, ""), stamp)
    return {"network_calls": 0, "cache_files": files, "restored_days": restored,
            "note": "Original cached fetched_at only; no prices, trades or alerts were reconstructed."}


def fetch_pages(client, route, **params):
    rows, pages = [], []
    for page in range(1, 101):
        result = client.get(route, **params, pageIndex=page, pageSize=1000)
        if not isinstance(result, dict):
            raise ValueError("Unexpected response shape")
        pages.append(result)
        if result.get("code") in (204, "204"):
            break
        if result.get("code", 200) not in (200, "200") or not isinstance(result.get("data"), list):
            raise ValueError("Invalid SSI response")
        rows.extend(result["data"])
        count = result.get("pagesCount", result.get("pageCount"))
        if count is not None and page >= int(count):
            break
        if count is None and len(result["data"]) < 1000:
            break
    else:
        raise ValueError("Pagination limit")
    # Some historical pages overlap. Preserve raw pages but do not double-count identical rows.
    distinct = {payload(row): row for row in rows}
    return list(distinct.values()), pages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--restore-fetch-times", type=Path, help="Recover source retrieval metadata from a saved trial, offline.")
    args = parser.parse_args()
    if args.restore_fetch_times:
        if args.start or args.end: parser.error("Use metadata restore separately from network backfill")
        console_utf8()
        print(json.dumps(restore_fetch_times(args.restore_fetch_times), ensure_ascii=False, indent=2))
        return 0
    if not args.start or not args.end: parser.error("--start and --end are required for network backfill")
    if not args.start <= args.end <= datetime.now(VN).date() or (args.end-args.start).days > 31:
        parser.error("Choose a past range of at most 32 days")
    console_utf8()
    days = [(args.start+timedelta(days=i)).isoformat() for i in range((args.end-args.start).days+1)
            if (args.start+timedelta(days=i)).weekday() < 5]
    out = ROOT / "data" / "trials" / (args.start.isoformat()+"_"+args.end.isoformat())
    out.mkdir(parents=True, exist_ok=True)
    backup = out / "before.sqlite3"
    if DB.exists() and not backup.exists():
        with closing(sqlite3.connect(DB.resolve().as_uri()+"?mode=ro", uri=True)) as src, closing(sqlite3.connect(backup)) as dst:
            src.backup(dst)
    token = authenticate(credentials())
    stocks = sync_catalog(token, datetime.now(VN).date())
    client = LimitedRequests(token)
    fmt = lambda value: value.strftime("%Y/%m/%d")
    params = {"from": fmt(args.start), "to": fmt(args.end)}
    print("Catalog:", len(stocks), "stocks; requested days:", ", ".join(days), flush=True)

    def fetch(key):
        board, symbol = key
        raw = out / (board+"_"+symbol+".json")
        try:
            if raw.exists():
                saved = json.loads(raw.read_text(encoding="utf-8"))
                rows = [r for page in saved["responses"] for r in page.get("data", [])]
                fetched_at = saved.get("fetched_at")
            else:
                rows, pages = fetch_pages(client, "data/securitiesSummary", symbol=symbol, **params)
                fetched_at = datetime.now(VN).isoformat()
                raw.write_text(json.dumps({"route": "data/securitiesSummary", "params": {"symbol": symbol, **params},
                    "fetched_at": fetched_at, "responses": pages}, ensure_ascii=False), encoding="utf-8")
            records = {}
            for row in rows:
                day = str(row.get("tradingDate", "")).replace("/", "-")
                if row.get("symbol") != symbol or day not in days:
                    continue
                records[day] = (day, board, symbol, *daily_amounts(board, row), payload(row))
            return key, list(records.values()), None, fetched_at
        except (OSError, ValueError, TypeError, KeyError) as error:
            return key, [], {"type": type(error).__name__, "http": getattr(error, "code", None)}, None

    failures = []
    ordered = sorted(stocks)
    with ThreadPoolExecutor(max_workers=6) as pool:
        for start in range(0, len(ordered), 30):
            results = list(pool.map(fetch, ordered[start:start+30]))
            with database() as db:
                for (board, symbol), records, error, fetched_at in results:
                    if error:
                        failures.append({"board": board, "symbol": symbol, **error})
                        continue
                    db.executemany("INSERT OR REPLACE INTO daily_summaries VALUES (?,?,?,?,?,?,?)", records)
                    if fetched_at:
                        for found_day in {record[0] for record in records}:
                            record_daily_fetch(db, found_day, fetched_at)
                    found = {r[0] for r in records}
                    db.executemany("INSERT OR REPLACE INTO daily_checks VALUES (?,?,?,?)",
                        [(day, board, symbol, "stored" if day in found else "no_record") for day in days])
            print("Checked", min(start+30, len(ordered)), "/", len(ordered), "; errors", len(failures), flush=True)

    index_errors = []
    with database() as db:
        indexes = [r[0] for r in db.execute("SELECT code FROM market_indexes ORDER BY code")]
    for day in days:
        for code in indexes:
            try:
                rows = client.get("data/indexSummary", index=code, tradingDate=day.replace("-", "/"))
                if isinstance(rows, dict) and rows.get("code") in (204, "204"):
                    rows = []
                if not isinstance(rows, list):
                    raise ValueError("Invalid index response")
                with database() as db:
                    db.executemany("INSERT OR REPLACE INTO index_daily VALUES (?,?,?)", [(day, code, payload(r))
                        for r in rows if str(r.get("tradingDate", "")).replace("/", "-") == day])
                    if any(str(r.get("tradingDate", "")).replace("/", "-") == day for r in rows):
                        record_daily_fetch(db, day, datetime.now(VN).isoformat())
            except (OSError, ValueError) as error:
                index_errors.append({"day": day, "index": code, "type": type(error).__name__})

    probes = []
    for board, symbol in [("HOSE", "SSI"), ("HNX", "PVS"), ("UPCOM", "ACV")]:
        try:
            rows, pages = fetch_pages(client, "data/ohlc", symbol=symbol, timeFrame="1m",
                **{"from": fmt(args.start)+" 00:00:00", "to": fmt(args.end)+" 23:59:59"})
            (out / ("ohlc_"+symbol+".json")).write_text(json.dumps({"fetched_at": datetime.now(VN).isoformat(),
                "route": "data/ohlc", "timeFrame": "1m", "responses": pages}, ensure_ascii=False), encoding="utf-8")
            probes.append({"board": board, "symbol": symbol, "bars": len(rows),
                "days": sorted({str(r.get("tradingDate", ""))[:10].replace("/", "-") for r in rows}),
                "fields": sorted(rows[0]) if rows else []})
        except (OSError, ValueError) as error:
            probes.append({"board": board, "symbol": symbol, "error": type(error).__name__, "http": getattr(error, "code", None)})

    with database() as db:
        coverage = [dict(r) for r in db.execute("""SELECT day, board, count(*) records,
            sum(buy IS NOT NULL AND sell IS NOT NULL AND matched_value IS NOT NULL) complete_fields,
            sum(matched_value > 0) positive_turnover FROM daily_summaries
            WHERE day BETWEEN ? AND ? GROUP BY day,board ORDER BY day,board""", (args.start.isoformat(), args.end.isoformat()))]
        real = {table: db.execute("SELECT count(*) FROM "+table+" WHERE substr("+column+",1,10) BETWEEN ? AND ?",
                (args.start.isoformat(), args.end.isoformat())).fetchone()[0]
                for table, column in [("snapshots", "at"), ("market_samples", "at"), ("stream_events", "at")]}
    report = {"generated_at": datetime.now(VN).isoformat(), "source": "SSI", "requested_days": days,
        "catalog": {board: sum(b == board for b, _ in stocks) for board in ("HOSE", "HNX", "UPCOM")},
        "coverage": coverage, "errors": failures, "index_errors": index_errors, "ohlc_probes": probes,
        "real_intraday_records": real,
        "limitations": ["OHLC candles cannot reconstruct tick-rule pressure or foreign intraday flow.",
            "Missing API records are not zero turnover or proof of a market holiday.",
            "Current catalog is not a point-in-time historical universe.",
            "No historical alerts or Telegram notifications were fabricated or sent."]}
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    return bool(failures or index_errors)


if __name__ == "__main__":
    raise SystemExit(main())
