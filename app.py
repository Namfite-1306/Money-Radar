"""Local dashboard server. The browser never receives API credentials."""
import argparse
from datetime import date, datetime
from functools import lru_cache
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import re
import secrets
import sqlite3
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from analysis_tools import comparison, context_data, enrich, holdings_for, market_dip_absorption
from evaluation import cumulative
import market_monitor
from events import audit_for, build_events, init_store, persist_events, review_event, ReviewConflict

from market_store import daily_view, in_scope, market_benchmarks, market_view
from models import score_sessions
from radar import DB, ROOT, VN, annotate, database, demo_snapshots, flow_windows, stored_snapshots

ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/events-ui.js": ("events-ui.js", "text/javascript"),
    "/session-guard.js": ("session-guard.js", "text/javascript"),
    "/monitor-ui.js": ("monitor-ui.js", "text/javascript"),
    "/market-study.js": ("market-study.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
MAX_BODY = 8192
MAX_DRAIN = 65536
lock = Lock()
ssi_cache = (0, None)
WRITE_TOKEN = secrets.token_urlsafe(32)


def pipeline_status(connection, source, rows, state):
    feed = connection.execute("SELECT state, at FROM feed WHERE id = 1").fetchone()
    counts = {board: n for board, n in connection.execute(
        "SELECT board, COUNT(*) FROM securities WHERE stock_type = 'Stock' AND as_of="
        "(SELECT as_of FROM market_sync WHERE name='catalog') GROUP BY board")}
    latest = connection.execute("SELECT MAX(day) FROM daily_summaries").fetchone()[0]
    processor = connection.execute("SELECT at, windows, events FROM workflow_runs WHERE name = 'events'").fetchone()
    return {"catalog": counts, "latest_daily": latest,
        "feed": dict(feed) if feed else None, "state": state,
        "processor": dict(processor) if processor else None,
        "intraday_symbols": len({(r["board"], r["symbol"]) for r in rows}),
        "windows": len(rows), "source": source,
        "security": "local-only", "workflow": "Phát hiện → Rà soát → Kết luận → Theo dõi kết quả"}


@lru_cache(maxsize=1)
def demo():
    rows = annotate(flow_windows(demo_snapshots()))
    score_sessions(rows)
    return rows


@lru_cache(maxsize=1)
def simulation_history(seeds):
    rows = annotate(flow_windows(demo_snapshots(seeds)))
    return rows, sorted({row["day"] for row in rows}, reverse=True)


@lru_cache(maxsize=4)
def simulation_day(seeds, day):
    rows, _ = simulation_history(seeds)
    history = [row.copy() if row["day"] == day else row for row in rows if row["day"] <= day]
    score_sessions(history, only_day=day)
    return [row for row in history if row["day"] == day]


def ssi():
    global ssi_cache
    with lock:
        if ssi_cache[1] is not None and monotonic() - ssi_cache[0] < 20:
            return ssi_cache[1]
        rows, status, last = [], "waiting", None
        if DB.is_file():
            with database() as connection:
                snapshots = stored_snapshots(connection)
                feed = connection.execute("SELECT * FROM feed WHERE id = 1").fetchone()
            now = datetime.now(VN)
            rows = annotate(flow_windows(snapshots, as_of=now))
            last = snapshots[-1].at.isoformat() if snapshots else None
            if feed:
                elapsed = (now - datetime.fromisoformat(feed["at"])).total_seconds()
                status = ("stale" if elapsed > 120 and feed["state"] in
                          {"receiving", "connected", "connecting", "retrying"} else feed["state"])
        score_sessions(rows)
        result = rows, status, last
        ssi_cache = monotonic(), result
        return result


def dashboard(source, requested_day, scope="ALL", exclude_noise=False):
    try:
        context = context_data()
        context_error = False
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        context = {"etf": [], "holdings": []}
        context_error = True
    if source == "ssi":
        rows, state, last = ssi()
        with database() as connection:
            dates = {row[0] for row in connection.execute("SELECT DISTINCT day FROM daily_summaries")}
            dates.update(row[0] for row in connection.execute("SELECT DISTINCT day FROM index_daily"))
            sampled = {row[0] for row in connection.execute("SELECT DISTINCT substr(at,1,10) FROM market_samples")}
            dates.update(sampled)
            days = sorted(dates | {row["day"] for row in rows}, reverse=True)
            # Open on the newest session that actually has intraday data. A day that only has end-of-day
            # figures (or none yet, e.g. before the open) would otherwise show an empty dashboard.
            live = sampled | {row["day"] for row in rows}
            day = requested_day if requested_day in days else (max(live) if live else (days[0] if days else None))
            scopes, selected, members = market_view(connection, scope, day)
            if selected["key"] != scope:
                raise ValueError("Unknown scope")
            benchmarks = market_benchmarks(connection, day, scopes)
            daily = daily_view(connection, day, selected["key"], members) if day else None
            history = [row.copy() for row in rows if in_scope(row, selected["key"], members) and "price" in row]
            enrich(connection, history, context)
            market_rows = [r for r in market_monitor.stored_windows(connection, datetime.now(VN), day)
                           if in_scope(r, selected["key"], members)]
        session = [row for row in history if row["day"] == day]
    else:
        from offline_lab import demo_store, demo_days, demo_windows
        with demo_store() as connection:
            days = demo_days(connection)
            day = requested_day if requested_day in days else days[0]
            reference = day
            scopes, selected, members = market_view(connection, scope, day)
            if selected["key"] != scope:
                raise ValueError("Unknown scope")
            benchmarks = []
            history = annotate(flow_windows(stored_snapshots(connection)))
            history = [r for r in history if r["day"] <= day and in_scope(r, scope, members)]
            score_sessions(history)
            enrich(None, history, context, simulated=True)
            session = [r for r in history if r["day"] == day]
            market_rows = [r for r in demo_windows(connection, day) if in_scope(r, scope, members)]
            monitor = market_monitor.view(connection, market_rows, day, source)
        state, last, daily = "demo", None, None
    events = build_events(history, day, source, exclude_noise) if day else []
    main_benchmark = benchmarks[0] if benchmarks else None
    bench_ret = None
    if main_benchmark and main_benchmark.get("change_pct") is not None:
        try:
            bench_ret = float(main_benchmark["change_pct"]) / 100.0
        except (ValueError, TypeError):
            pass
    dip_absorbers = market_dip_absorption(session, bench_ret) if bench_ret is not None else []

    with database() as connection:
        init_store(connection)
        persist_events(connection, events)
        pipeline = pipeline_status(connection, source, session, state)
        if source == "ssi": monitor = market_monitor.view(connection, market_rows, day, source)
    return {
        "source": source, "day": day, "days": days, "rows": session,
        "state": state, "last": last, "scopes": scopes, "scope": selected, "daily": daily,
        "benchmarks": benchmarks,
        "benchmark_day": day if source == "ssi" else reference,
        "study": comparison(history, day, exclude_noise) if day else {},
        "etf_events": [event for event in context["etf"] if event["day"] == day] if source == "ssi" else [],
        "context_error": context_error,
        "events": events, "pipeline": pipeline, "csrf_token": WRITE_TOKEN,
        "monitor": monitor,
        "dip_absorption": [r["symbol"] for r in dip_absorbers[:10]],
    }


SESSION_TABLES = (("daily_summaries", "day"), ("index_daily", "day"),
                  ("market_samples", "cutoff"), ("snapshots", "cutoff"))
seed_cache = {}


def known_day(connection, requested):
    """The requested session if any store has it, else the newest one; index lookups only, no scans."""
    latest, live = "", ""
    for table, column in SESSION_TABLES:  # constant names, never user input
        if requested and connection.execute(
                "SELECT 1 FROM {0} WHERE {1} >= ? AND {1} < ? LIMIT 1".format(table, column),
                (requested, requested + "~")).fetchone():
            return requested
        top = connection.execute("SELECT MAX({}) FROM {}".format(column, table)).fetchone()[0]
        if top:
            latest = max(latest, top[:10])
            if table in {"market_samples", "snapshots"}:
                live = max(live, top[:10])
    return live or latest or None


def latest_window(windows):
    return max(windows, key=lambda r: r["slot"], default=None)


def stock_monitor(source, requested_day, symbol):
    """What stock_report needs about one symbol.

    The full dashboard rebuilds every window of every symbol and writes events; a report for one
    symbol needs neither. This reads one symbol's samples and writes nothing.
    """
    if source == "ssi":
        with database() as connection:
            day = known_day(connection, requested_day)
            windows = market_monitor.stored_windows(connection, datetime.now(VN), day, symbol) if day else []
    else:
        from offline_lab import demo_store, demo_days, demo_windows
        with demo_store() as connection:
            days = demo_days(connection)
            day = requested_day if requested_day in days else days[0]
            windows = demo_windows(connection, day, symbol)
    current = latest_window(windows)
    return {"source": source, "day": day, "stocks": [current] if current else []}


evaluation_cache = {}
readiness_cache = {}


def evaluation_view(scope, last, top, exclude_noise):
    """Cumulative event evaluation over stored SSI sessions (cached briefly: it replays history)."""
    key = scope, last, top, exclude_noise
    with lock:
        cached = evaluation_cache.get(key)
        if cached and monotonic() - cached[0] < 60:
            return cached[1]
    try:
        context = context_data()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        context = {"etf": [], "holdings": []}
    rows, _, _ = ssi()
    result = {"days": [], "events": 0, "top_k": top, "horizons": {}}
    if rows:
        with database() as connection:
            latest = max(row["day"] for row in rows)
            _, selected, members = market_view(connection, scope, latest)
            if selected["key"] != scope:
                raise ValueError("Unknown scope")
            history = [row.copy() for row in rows if in_scope(row, selected["key"], members) and "price" in row]
            enrich(connection, history, context)
        result = cumulative(history, "ssi", last=last, top_k=top, exclude_noise=exclude_noise)
    with lock:
        evaluation_cache[key] = monotonic(), result
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = "Radar"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def authorized_request(self, write=False):
        hosts = {"127.0.0.1:" + str(self.server.server_port), "localhost:" + str(self.server.server_port)}
        host = self.headers.get("Host", "")
        if host not in hosts or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.error(403, "Chỉ chấp nhận truy cập cục bộ cùng nguồn.")
            return False
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + host:
            self.error(403, "Nguồn yêu cầu không hợp lệ.")
            return False
        if write and (origin != "http://" + host or not secrets.compare_digest(
                self.headers.get("X-Radar-Token", "").encode(), WRITE_TOKEN.encode())):
            self.error(403, "Phiên không hợp lệ. Tải lại trang trước khi lưu.")
            return False
        return True

    def do_GET(self):
        if not self.authorized_request():
            return
        try:
            self.get()
        except (ValueError, TypeError, KeyError):
            self.error(400, "Tham số hoặc dữ liệu không hợp lệ.")
        except (OSError, sqlite3.Error):
            logging.warning("Không đọc được dữ liệu dashboard.")
            self.error(503, "Dữ liệu tạm thời chưa sẵn sàng. Hãy thử lại.")

    def get(self):
        if len(self.path) > 2048:
            self.error(414, "Yêu cầu quá dài.")
            return
        url = urlsplit(self.path)
        query = parse_qs(url.query, keep_blank_values=True, max_num_fields=8)
        if any(len(values) != 1 for values in query.values()):
            raise ValueError("Duplicate parameter")
        if url.path == "/api/radar":
            if set(query) - {"source", "day", "scope", "exclude_noise"}:
                raise ValueError("Unknown parameter")
            source = query.get("source", ["demo"])[0]
            if source not in {"demo", "ssi"}:
                self.send_error(400)
                return
            day = query.get("day", [None])[0] or None
            if day:
                date.fromisoformat(day)
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    raise ValueError("Invalid date")
            scope = query.get("scope", ["ALL"])[0]
            if not re.fullmatch(r"ALL|HOSE|HNX|UPCOM|index:[A-Za-z0-9_-]{1,30}", scope):
                raise ValueError("Invalid scope")
            if query.get("exclude_noise", ["0"])[0] not in {"0", "1"}:
                raise ValueError("Invalid filter")
            result = dashboard(source, day, scope,
                               query.get("exclude_noise") == ["1"])
            body = json.dumps(result, allow_nan=False, separators=(",", ":")).encode("utf-8")
            self.reply(body, "application/json")
            return
        if url.path == "/api/evaluation":
            if set(query) - {"scope", "last", "top", "exclude_noise"}:
                raise ValueError("Unknown parameter")
            scope = query.get("scope", ["ALL"])[0]
            if not re.fullmatch(r"ALL|HOSE|HNX|UPCOM|index:[A-Za-z0-9_-]{1,30}", scope):
                raise ValueError("Invalid scope")
            last, top = (int(query.get(name, [default])[0]) for name, default in (("last", "20"), ("top", "20")))
            if not (1 <= last <= 60 and 1 <= top <= 200) or query.get("exclude_noise", ["0"])[0] not in {"0", "1"}:
                raise ValueError("Invalid range")
            result = evaluation_view(scope, last, top, query.get("exclude_noise") == ["1"])
            self.reply(json.dumps(result, allow_nan=False, separators=(",", ":")).encode("utf-8"),
                       "application/json")
            return
        if url.path == "/api/market-evaluation":
            if set(query) - {"day", "board", "symbol", "source", "scope", "unit"}:
                raise ValueError("Unknown parameter")
            day = query.get("day", [None])[0] or None
            board = query.get("board", [None])[0] or None
            symbol = query.get("symbol", [None])[0] or None
            source = query.get("source", ["ssi"])[0]
            if source not in {"ssi", "demo"}:
                raise ValueError("Invalid source")
            if day:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    raise ValueError("Invalid date")
                date.fromisoformat(day)
            if board is not None and board not in {"HOSE", "HNX", "UPCOM"}:
                raise ValueError("Invalid board")
            if symbol is not None and not re.fullmatch(r"[A-Z0-9]{1,12}", symbol):
                raise ValueError("Invalid symbol")
            scope = query.get("scope", ["ALL"])[0]
            unit = query.get("unit", ["episode"])[0]
            if unit not in {"episode", "window"}:
                raise ValueError("Invalid unit")
            from offline_lab import demo_store, demo_summary
            with (demo_store() if source == "demo" else database()) as connection:
                _, selected, members = market_view(connection, scope, day)
                if selected["key"] != scope:
                    raise ValueError("Unknown scope")
            if source == "demo":
                result = demo_summary(day, board, symbol, scope, members, unit)
            else:
                from market_events import summary
                with database() as connection:
                    result = summary(connection, day, board, symbol, scope=scope, members=members, unit=unit)
            self.reply(json.dumps(result, allow_nan=False).encode(), "application/json")
            return
        if url.path == "/api/market-dossier":
            identity = query.get("id", [""])[0]
            source = query.get("source", ["ssi"])[0]
            if set(query)-{"id","source"} or not re.fullmatch(r"[a-f0-9]{64}", identity) or source not in {"ssi","demo"}:
                raise ValueError("Invalid dossier")
            from offline_lab import demo_store
            from market_events import dossier
            with (demo_store() if source == "demo" else database()) as connection:
                result = dossier(connection, identity, "synthetic" if source == "demo" else "ssi")
            if result is None:
                self.send_error(404)
                return
            result["source"] = source
            self.reply(json.dumps(result, allow_nan=False).encode(), "application/json")
            return
        if url.path == "/api/readiness":
            if set(query) - {"mode"}:
                raise ValueError("Unknown parameter")
            mode = query.get("mode", ["live"])[0]
            if mode not in {"demo", "live"}:
                raise ValueError("Invalid mode")
            key = str(DB), mode
            cached = readiness_cache.get(key)
            if not cached or monotonic()-cached[0] > 20:
                from preflight import inspect
                result = inspect(db_path=DB, mode=mode, write_probe=False)
                readiness_cache[key] = monotonic(), result
            else:
                result = cached[1]
            self.reply(json.dumps(result, allow_nan=False).encode(), "application/json")
            return
        if url.path == "/api/stock-report":
            if set(query)-{"symbol","day","source","explain"}:
                raise ValueError("Unknown parameter")
            symbol=query.get("symbol",[""])[0]
            source=query.get("source",["ssi"])[0]
            day=query.get("day",[None])[0] or None
            if not re.fullmatch(r"[A-Z0-9]{1,12}",symbol) or source not in {"ssi","demo"}:
                raise ValueError("Invalid report")
            if day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                raise ValueError("Invalid date")
            if day: date.fromisoformat(day)
            monitor = stock_monitor(source, day, symbol)
            from offline_lab import demo_store
            with (demo_store() if source == "demo" else database()) as connection:
                report=market_monitor.stock_report(connection,symbol,monitor)
            self.reply(json.dumps(report,ensure_ascii=False,allow_nan=False).encode(),"application/json")
            return
        if url.path == "/api/holdings":
            symbol = query.get("symbol", [""])[0].strip().upper()
            if set(query) - {"symbol"} or not re.fullmatch(r"[A-Z0-9]{1,12}", symbol):
                raise ValueError("Invalid symbol")
            try:
                result = holdings_for(context_data(), symbol)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                self.send_error(422)
                return
            self.reply(json.dumps(result, ensure_ascii=False).encode("utf-8"), "application/json")
            return
        if url.path == "/api/event-audit":
            identity = query.get("id", [""])[0]
            if set(query) != {"id"} or not re.fullmatch(r"[a-f0-9]{32}", identity):
                raise ValueError("Invalid event")
            with database() as connection:
                init_store(connection)
                audit = audit_for(connection, identity)
            self.reply(json.dumps(audit, ensure_ascii=False).encode(), "application/json")
            return
        if url.path in ASSETS:
            filename, mime = ASSETS[url.path]
            self.reply((ROOT / "web" / filename).read_bytes(), mime)
        else:
            self.send_error(404)

    def do_POST(self):
        # Always consume (a bounded part of) the body before replying: answering with an
        # unread body makes Windows reset the connection and the client never sees the error.
        self.close_connection = True
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        raw = self.rfile.read(min(max(size, 0), MAX_DRAIN)) if size > 0 else b""
        if not self.authorized_request(write=True):
            return
        if self.path not in {"/api/event-review", "/api/monitor-preferences", "/api/ssi-context"}:
            self.error(404, "Không tìm thấy chức năng.")
            return
        try:
            if self.headers.get("Content-Type") != "application/json" or self.headers.get("Transfer-Encoding"):
                self.error(415, "Yêu cầu cần JSON.")
                return
            if not 0 < size <= MAX_BODY:
                self.error(413, "Nội dung quá dài hoặc trống.")
                return
            body = json.loads(raw)
            if self.path == "/api/monitor-preferences":
                with database() as connection:
                    result=market_monitor.save_preferences(connection,body)
                self.reply(json.dumps(result,ensure_ascii=False).encode(),"application/json")
                return
            if self.path == "/api/ssi-context":
                if not isinstance(body,dict) or set(body)!={"symbol"} or not isinstance(body["symbol"],str) or not re.fullmatch(r"[A-Z0-9]{1,12}",body["symbol"]):
                    raise ValueError("Invalid symbol")
                from ssi_context import fetch_context
                with database() as connection:
                    known=connection.execute("SELECT 1 FROM securities WHERE symbol=? AND stock_type='Stock'",(body["symbol"],)).fetchone()
                    if not known:raise ValueError("Unknown symbol")
                    result=fetch_context(connection,body["symbol"])
                self.reply(json.dumps(result,ensure_ascii=False).encode(),"application/json")
                return
            if not isinstance(body, dict) or set(body) != {"id", "state", "note", "revision", "fingerprint"}:
                raise ValueError("Nội dung rà soát không hợp lệ.")
            if not isinstance(body["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", body["id"]):
                raise ValueError("Mã sự kiện không hợp lệ.")
            if not isinstance(body["state"], str) or not isinstance(body["fingerprint"], str):
                raise ValueError("Trạng thái không hợp lệ.")
            with database() as connection:
                init_store(connection)
                result = review_event(connection, body["id"], body["state"], body["note"],
                    body["revision"], body["fingerprint"])
            self.reply(json.dumps(result, ensure_ascii=False).encode(), "application/json")
        except ReviewConflict as error:
            self.error(409, str(error))
        except market_monitor.PreferenceConflict as error:
            self.error(409, str(error))
        except LookupError as error:
            self.error(404, str(error))
        except (ValueError, TypeError):
            self.error(400, "Nội dung không hợp lệ. Cần lý do và bước Đang rà soát trước khi kết luận."
                if self.path=="/api/event-review" else "Nội dung không hợp lệ. Kiểm tra mã SSI, ngưỡng và kiểu dữ liệu cấu hình.")
        except (OSError, sqlite3.Error):
            self.error(503, "Chưa lưu được. Hãy thử lại.")

    def error(self, code, message):
        self.reply(json.dumps({"error": message}, ensure_ascii=False).encode(), "application/json", code)

    def reply(self, body, mime, code=200):
        accept_encoding = self.headers.get("Accept-Encoding", "")
        compressed = False
        if "gzip" in accept_encoding and len(body) > 512 and any(t in mime for t in ("json", "text", "javascript", "css")):
            body = gzip.compress(body, compresslevel=6)
            compressed = True
        self.send_response(code)
        content_type = mime + ("; charset=utf-8" if any(t in mime for t in ("text", "json", "javascript", "css")) else "")
        self.send_header("Content-Type", content_type)
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                         "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8765, type=int)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        print("Foreign Flow Radar: http://127.0.0.1:{}".format(args.port), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
