"""SQLite tables for the SSI universe, subscriptions and historical data."""
import json
from datetime import datetime, timedelta, timezone

BENCHMARKS = {"HOSE": "VNINDEX", "HNX": "HNXINDEX", "UPCOM": "UPCOMINDEX"}
BOARD_LABELS = {"ALL": "Cả 3 sàn", "HOSE": "HSX (HOSE)", "HNX": "HNX", "UPCOM": "UPCoM"}
INDEX_LABELS = {"VNINDEX": "VN-Index", "HNXINDEX": "HNX-Index", "UPCOMINDEX": "UPCoM-Index"}
PRIMARY_INDEXES = ("VNINDEX", "VN30", "VN100", "HNXINDEX", "HNX30", "UPCOMINDEX")

SCHEMA = """
CREATE TABLE IF NOT EXISTS telegram_sent (
    day TEXT, board TEXT, symbol TEXT, slot TEXT,
    PRIMARY KEY (day, board, symbol, slot)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS securities (
    board TEXT, symbol TEXT, stock_type TEXT, name TEXT, as_of TEXT, payload TEXT,
    PRIMARY KEY (board, symbol)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS market_indexes (
    code TEXT PRIMARY KEY, board TEXT, name TEXT
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS index_members (
    code TEXT, as_of TEXT, board TEXT, symbol TEXT,
    PRIMARY KEY (code, as_of, board, symbol)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS market_sync (
    name TEXT PRIMARY KEY, as_of TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS stream_events (
    day TEXT, board TEXT, symbol TEXT, kind TEXT, at TEXT, payload TEXT,
    PRIMARY KEY (day, board, symbol, kind, at, payload)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS daily_summaries (
    day TEXT, board TEXT, symbol TEXT, buy INTEGER, sell INTEGER,
    matched_value INTEGER, payload TEXT,
    PRIMARY KEY (day, board, symbol)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS daily_summaries_symbol ON daily_summaries (symbol, day);
CREATE TABLE IF NOT EXISTS index_daily (
    day TEXT, code TEXT, payload TEXT, PRIMARY KEY (day, code)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS daily_checks (
    day TEXT, board TEXT, symbol TEXT, state TEXT NOT NULL,
    PRIMARY KEY (day, board, symbol)
) WITHOUT ROWID;
"""


def payload(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def record_daily_fetch(connection, day, fetched_at):
    stamp = datetime.fromisoformat(fetched_at)
    if stamp.tzinfo is None:
        raise ValueError("Fetch timestamp must include its timezone")
    normalized = stamp.astimezone(timezone(timedelta(hours=7))).isoformat()
    connection.execute("INSERT INTO market_sync(name,as_of) VALUES (?,?) ON CONFLICT(name) "
        "DO UPDATE SET as_of=MAX(market_sync.as_of,excluded.as_of)", ("daily_fetched_at:"+day, normalized))


def save_catalog(connection, as_of, catalog):
    connection.execute("DELETE FROM securities WHERE as_of = ?", (as_of,))
    connection.executemany(
        "INSERT OR REPLACE INTO securities VALUES (?, ?, ?, ?, ?, ?)",
        ((board, row["symbol"].upper(), row.get("stockType"), row.get("symbolNameVi"),
          as_of, payload(row)) for board, rows in catalog.items() for row in rows if row.get("symbol")),
    )
    connection.execute("INSERT OR REPLACE INTO market_sync VALUES ('catalog', ?)", (as_of,))


def catalog_stocks(connection):
    return {(r["board"], r["symbol"]) for r in connection.execute(
        """SELECT board, symbol FROM securities WHERE stock_type = 'Stock'
           AND as_of = (SELECT as_of FROM market_sync WHERE name = 'catalog')"""
    )}


def save_indexes(connection, as_of, indexes, members):
    connection.executemany(
        "INSERT OR REPLACE INTO market_indexes VALUES (?, ?, ?)",
        ((code, board, name) for code, (board, name) in indexes.items()),
    )
    for code, stocks in members.items():
        connection.execute("DELETE FROM index_members WHERE code = ? AND as_of = ?", (code, as_of))
        connection.executemany(
            "INSERT INTO index_members VALUES (?, ?, ?, ?)",
            ((code, as_of, board, symbol) for board, symbol in stocks),
        )


def index_members(connection, code, day):
    dates = connection.execute(
        """SELECT MAX(CASE WHEN as_of <= ? THEN as_of END), MIN(as_of)
           FROM index_members WHERE code = ?""", (day, code)
    ).fetchone()
    as_of = dates[0] or dates[1]
    return as_of, {(row["board"], row["symbol"]) for row in connection.execute(
        "SELECT board, symbol FROM index_members WHERE code = ? AND as_of = ?", (code, as_of)
    )}


def market_view(connection, scope, day):
    scopes = [{"key": key, "label": name, "group": "board"} for key, name in BOARD_LABELS.items()]
    codes = [row[0] for row in connection.execute(
        """SELECT code FROM market_indexes WHERE EXISTS
           (SELECT 1 FROM index_members WHERE index_members.code = market_indexes.code)
           ORDER BY code"""
    )]
    for code in [c for c in PRIMARY_INDEXES if c in codes] + [c for c in codes if c not in PRIMARY_INDEXES]:
        scopes.append({"key": "index:" + code, "label": INDEX_LABELS.get(code, code), "group": "index"})
    selected = next((item for item in scopes if item["key"] == scope), scopes[0])
    key = selected["key"]
    code = key.partition(":")[2]
    as_of = None
    members = None
    if code:
        as_of, members = index_members(connection, code, day)
        benchmark_board = next((board for board, benchmark in BENCHMARKS.items() if benchmark == code), None)
        if benchmark_board:
            members = {(board, symbol) for board, symbol in members if board == benchmark_board}
        tracked = len(members)
    else:
        tracked = sum(key == "ALL" or board == key for board, _ in catalog_stocks(connection))
    return scopes, {**selected, "as_of": as_of, "tracked": tracked}, members


def in_scope(row, scope, members):
    if members is not None:
        return (row["board"], row["symbol"]) in members
    return scope == "ALL" or row["board"] == scope


def simulation_seeds(connection):
    stocks = catalog_stocks(connection)
    seeds = {}
    for row in connection.execute(
        """SELECT board, symbol, buy, sell, matched_value, payload FROM daily_summaries
           WHERE buy IS NOT NULL AND sell IS NOT NULL AND matched_value > 0 ORDER BY day DESC"""
    ):
        key = row["board"], row["symbol"]
        if key not in stocks or key in seeds:
            continue
        # A seed must fit matched turnover; don't turn inconsistent units or deals into 100% flow.
        if max(row["buy"], row["sell"]) > row["matched_value"]:
            continue
        try:
            price = float(json.loads(row["payload"])["close"])
        except (ValueError, TypeError, KeyError):
            continue
        if 0 < price < float("inf"):
            seeds[key] = (row["matched_value"], row["buy"], row["sell"], price)
    return tuple((*key, *seed) for key, seed in sorted(seeds.items()))


def index_display(code, source=None):
    source = source or {}
    return {"key": "index:" + code, "name": INDEX_LABELS.get(code, code),
            "close": source.get("indexValue"), "change_pct": source.get("indexChangePercentage")}


def market_benchmarks(connection, day, scopes):
    available = {scope["key"] for scope in scopes}
    summaries = {row["code"]: json.loads(row["payload"]) for row in connection.execute(
        "SELECT code, payload FROM index_daily WHERE day = ?", (day,)
    )}
    return [index_display(code, summaries.get(code)) for code in PRIMARY_INDEXES
            if "index:" + code in available]


def daily_view(connection, day, scope, members):
    rows = [row for row in connection.execute(
        "SELECT board, symbol, buy, sell, matched_value, payload FROM daily_summaries WHERE day = ?", (day,)
    ) if in_scope(row, scope, members)]
    checked = sum(in_scope(row, scope, members) for row in connection.execute(
        "SELECT board, symbol FROM daily_checks WHERE day = ?", (day,)
    ))
    code = scope.partition(":")[2] or BENCHMARKS.get(scope)
    official = connection.execute("SELECT payload FROM index_daily WHERE day = ? AND code = ?",
                                  (day, code)).fetchone()
    if not rows and not official and not checked:
        return None
    usable, flagged = [], 0
    for row in rows:
        if row["buy"] is None or row["sell"] is None:
            continue
        raw = json.loads(row["payload"])
        try:
            total = float(row["matched_value"] or 0) + float(raw.get("totalDealValue") or 0)
        except (TypeError, ValueError):
            total = 0
        if total > 0 and max(row["buy"], row["sell"]) > total * 1.001:
            flagged += 1
            continue
        usable.append({key: row[key] for key in ("board", "symbol", "buy", "sell")})
        usable[-1]["net"] = row["buy"] - row["sell"]
    index = index_display(code, json.loads(official["payload"])) if official else None
    fetched = connection.execute("SELECT as_of FROM market_sync WHERE name=?", ("daily_fetched_at:"+day,)).fetchone()
    return {"records": len(rows), "checked": checked, "complete": len(usable), "flagged": flagged,
            "fetched_at": fetched[0] if fetched else None,
            "fetched_at_scope": "all_boards",
            "net": sum(row["net"] for row in usable) if usable else None, "index": index,
            "leaders": sorted(usable, key=lambda row: (-abs(row["net"]), row["symbol"]))[:10]}
