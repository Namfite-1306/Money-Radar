"""Compare stored SSI v3 closing observations with SSI v3 daily summaries."""
import argparse
import csv
from datetime import date, datetime
from decimal import InvalidOperation
from urllib.error import HTTPError

from radar import BLOCKS, EOD_CUTOFF, ROOT, VN, daily_foreign_value, database
from ssi import authenticate, credentials, request


def normalize(row, board="HOSE"):
    day = date.fromisoformat(row["tradingDate"].replace("/", "-")).isoformat()
    buy, sell = (daily_foreign_value(board, row.get(k))
                 for k in ("totalForeignBuyValue", "totalForeignSellValue"))
    net = buy - sell if buy is not None and sell is not None else None
    return day, row["symbol"].upper(), buy, sell, net


def reconcile(symbol, start, end, token):
    params = {"symbol": symbol, "pageSize": 100, "from": start.strftime("%Y/%m/%d"),
              "to": end.strftime("%Y/%m/%d"), "pageIndex": 1}
    info = request("data/securitiesByBoard", params={"symbol": symbol}, token=token)
    board = next((row.get("board") for row in info if row.get("board") in BLOCKS), None)
    if board is None:
        raise ValueError("SSI không trả sàn giao dịch của mã.")
    with database() as connection:
        while True:
            result = request("data/securitiesSummary", params=params, token=token)
            if result.get("code") in (204, "204"):
                return
            if result.get("code", 200) not in (200, "200") or not isinstance(result.get("data"), list):
                raise ValueError("SSI không trả dữ liệu cuối ngày hợp lệ.")
            for raw in result["data"]:
                day, ticker, buy, sell, net = normalize(raw, board)
                if ticker != symbol or not start.isoformat() <= day <= end.isoformat():
                    continue
                cutoff = datetime.combine(date.fromisoformat(day), EOD_CUTOFF, VN).isoformat()
                last = connection.execute(
                    "SELECT buy, sell, room_at FROM snapshots WHERE cutoff = ? AND symbol = ?",
                    (cutoff, ticker),
                ).fetchone()
                stream_net = last["buy"] - last["sell"] if last else None
                difference = stream_net - net if stream_net is not None and net is not None else None
                yield day, ticker, buy, sell, net, stream_net, difference, last["room_at"] if last else None
            if params["pageIndex"] >= int(result["pagesCount"]):
                return
            params["pageIndex"] += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol")
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    args = parser.parse_args()
    if not args.start <= args.end < datetime.now(VN).date():
        parser.error("Chọn khoảng ngày đã kết thúc, định dạng YYYY-MM-DD.")
    symbol = args.symbol.upper()
    if not (symbol.isascii() and symbol.isalnum()):
        parser.error("Mã chứng khoán chỉ gồm chữ và số.")
    try:
        keys = credentials()
    except ValueError as error:
        parser.error(str(error))
    try:
        rows = sorted(reconcile(symbol, args.start, args.end, authenticate(keys)))
    except HTTPError as error:
        raise SystemExit(f"SSI trả HTTP {error.code} khi lấy dữ liệu cuối ngày.") from None
    except (OSError, KeyError, ValueError, TypeError, InvalidOperation) as error:
        raise SystemExit(f"Không lấy được dữ liệu SSI ({type(error).__name__}).") from None
    out = ROOT / "data" / f"ssi-{symbol}.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("date", "symbol", "ssi_buy", "ssi_sell", "ssi_net",
                         "stream_net", "stream_minus_daily", "stream_room_at"))
        writer.writerows(rows)
    print(f"SSI rows: {len(rows)} ({out.name})")


if __name__ == "__main__":
    main()
