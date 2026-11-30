"""Synchronize SSI market catalogs and optionally backfill one daily session."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import InvalidOperation
from itertools import islice
from threading import Lock
from time import monotonic, sleep
from urllib.error import HTTPError, URLError

from market_store import catalog_stocks, payload, save_catalog, save_indexes, record_daily_fetch
from radar import BLOCKS, VN, amount, daily_foreign_value, database
from ssi import authenticate, credentials, request, securities_catalog


class LimitedRequests:
    def __init__(self, token):
        self.token = token
        self.lock = Lock()
        self.next_request = 0

    def get(self, route, **params):
        for attempt in range(4):
            with self.lock:
                sleep(max(0, self.next_request - monotonic()))
                self.next_request = monotonic() + .22
            try:
                return request(route, params=params, token=self.token)
            except HTTPError as error:
                if attempt == 3 or error.code not in {429, 500, 502, 503, 504}:
                    raise
                wait = error.headers.get("Retry-After", "")
                with self.lock:
                    self.next_request = max(self.next_request, monotonic() + (
                        min(60, int(wait)) if wait.isdigit() else 2 ** attempt
                    ))
            except (URLError, TimeoutError):
                if attempt == 3:
                    raise
                sleep(2 ** attempt)


def sync_catalog(token, day):
    as_of = day.isoformat()
    with database() as connection:
        stocks = catalog_stocks(connection)
        sync = dict(connection.execute("SELECT name, as_of FROM market_sync"))
    if not stocks or sync.get("catalog") != as_of:
        catalog = securities_catalog(token)
        with database() as connection:
            save_catalog(connection, as_of, catalog)
            stocks = catalog_stocks(connection)
    if sync.get("indexes") == as_of:
        return stocks
    client = LimitedRequests(token)
    indexes, members = {}, {}
    for row in client.get("data/indexList"):
        code, board = str(row.get("index", "")).strip().upper(), row.get("board")
        if code and board in BLOCKS:
            indexes[code] = board, row.get("indexName") or code
    if not indexes:
        raise ValueError("SSI không trả danh mục chỉ số.")
    for code in indexes:
        try:
            rows = client.get("data/securitiesByBoard", index=code)
        except HTTPError as error:
            if error.code not in {400, 404}:
                raise
            continue
        if isinstance(rows, list):
            matched = {(r.get("board"), str(r.get("symbol", "")).upper()) for r in rows} & stocks
            if matched:
                members[code] = matched
    with database() as connection:
        save_indexes(connection, as_of, indexes, members)
        connection.execute("INSERT OR REPLACE INTO market_sync VALUES ('indexes', ?)", (as_of,))
    return stocks


def optional_amount(value):
    try:
        return amount(value) if value not in (None, "") else None
    except (InvalidOperation, ValueError):
        return None


def sync_daily(token, day, refresh=False):
    iso = day.isoformat()
    trading_date = day.strftime("%Y/%m/%d")
    client = LimitedRequests(token)
    with database() as connection:
        stocks = catalog_stocks(connection)
        done = {(r["board"], r["symbol"]) for r in connection.execute(
            "SELECT board, symbol FROM daily_checks WHERE day = ?", (iso,)
        )}
        indexes = [r["code"] for r in connection.execute("SELECT code FROM market_indexes")]

    if not stocks:
        raise ValueError("Chưa có danh mục cổ phiếu SSI.")
    for code in indexes:
        try:
            rows = client.get("data/indexSummary", index=code, tradingDate=trading_date)
        except HTTPError as error:
            if error.code not in {400, 404}:
                raise
            continue
        if isinstance(rows, list):
            with database() as connection:
                valid = [r for r in rows if r.get("tradingDate") in {trading_date, iso}]
                connection.executemany(
                    "INSERT OR REPLACE INTO index_daily VALUES (?, ?, ?)",
                    ((iso, code, payload(r)) for r in rows if r.get("tradingDate") in {trading_date, iso}),
                )
                if valid: record_daily_fetch(connection, iso, datetime.now(VN).isoformat())

    def fetch(key):
        board, symbol = key
        try:
            data = client.get("data/securitiesSummary", symbol=symbol,
                              **{"from": trading_date, "to": trading_date}, pageSize=10)
            if data.get("code") in (204, "204"):
                return key, "no_record", None
            if data.get("code", 200) not in (200, "200") or not isinstance(data.get("data"), list):
                return key, "error", None
            for row in data["data"]:
                if row.get("symbol") == symbol and row.get("tradingDate") in {trading_date, iso}:
                    buy, sell, matched = daily_amounts(board, row)
                    return key, "stored", (iso, board, symbol, buy, sell, matched, payload(row))
            return key, "no_record", None
        except (OSError, ValueError):
            return key, "error", None

    queue = iter(sorted(stocks if refresh else stocks - done))
    processed = errors = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        while True:
            batch = list(islice(queue, 30))
            if not batch:
                break
            results = list(pool.map(fetch, batch))
            with database() as connection:
                connection.executemany("INSERT OR REPLACE INTO daily_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                                       (row for _, _, row in results if row is not None))
                if any(row is not None for _, _, row in results):
                    record_daily_fetch(connection, iso, datetime.now(VN).isoformat())
                connection.executemany("INSERT OR REPLACE INTO daily_checks VALUES (?, ?, ?, ?)",
                                       ((iso, *key, state) for key, state, _ in results if state != "error"))
            errors += sum(state == "error" for _, state, _ in results)
            processed += len(batch)
            if processed % 150 == 0:
                print(f"{iso}: đã kiểm tra {processed} mã", flush=True)
    return processed, errors


def daily_amounts(board, row):
    values = []
    for field in ("totalForeignBuyValue", "totalForeignSellValue"):
        try:
            values.append(daily_foreign_value(board, row.get(field)))
        except (InvalidOperation, ValueError):
            values.append(None)
    return values[0], values[1], optional_amount(row.get("totalMatchValue"))


def sync_completed_session(keys, day):
    iso = day.isoformat()
    marker = "daily:" + iso
    with database() as connection:
        completed = connection.execute("SELECT as_of FROM market_sync WHERE name = ?", (marker,)).fetchone()
        if completed and completed[0] >= iso:
            return
    token = authenticate(keys)
    sync_catalog(token, datetime.now(VN).date())
    probe = request("data/indexSummary", params={
        "index": "VNINDEX", "tradingDate": day.strftime("%Y/%m/%d"),
    }, token=token)
    valid_dates = {iso, day.strftime("%Y/%m/%d")}
    if not isinstance(probe, list) or not any(row.get("tradingDate") in valid_dates for row in probe):
        return
    # Index points can be published before stock-level foreign values.
    stamp = day.strftime("%Y/%m/%d")
    stock = request("data/securitiesSummary", params={"symbol": "SSI", "from": stamp, "to": stamp},
                    token=token)
    if not any(row.get("tradingDate") in valid_dates and all(row.get(field) not in (None, "") for field in
               ("totalForeignBuyValue", "totalForeignSellValue")) for row in stock.get("data") or []):
        return
    with database() as connection:
        provisional = connection.execute(
            "SELECT EXISTS(SELECT 1 FROM daily_checks WHERE day = ?) AND "
            "NOT EXISTS(SELECT 1 FROM daily_summaries WHERE day = ? AND buy IS NOT NULL AND sell IS NOT NULL)",
            (iso, iso),
        ).fetchone()[0]
    _, errors = sync_daily(token, day, refresh=bool(provisional))
    if not errors:
        with database() as connection:
            connection.execute("INSERT OR REPLACE INTO market_sync VALUES (?, ?)", (marker, iso))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=date.fromisoformat)
    parser.add_argument("--refresh", action="store_true", help="Đọc lại cả mã đã kiểm tra của phiên.")
    args = parser.parse_args()
    today = datetime.now(VN).date()
    if args.day and args.day > today:
        parser.error("Ngày giao dịch phải từ hôm nay trở về trước.")
    try:
        token = authenticate(credentials())
        stocks = sync_catalog(token, today)
        print(f"SSI: đã lưu danh mục {len(stocks)} cổ phiếu", flush=True)
        if args.day:
            processed, errors = sync_daily(token, args.day, args.refresh)
            print(f"SSI {args.day}: {processed} mã kiểm tra, {errors} lỗi", flush=True)
            return bool(errors)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Đồng bộ SSI thất bại ({type(error).__name__}).") from None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
