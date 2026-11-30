"""Request handling for the Vercel deployment, independent of the HTTP runtime so it can be tested.

The collector worker publishes pre-computed dashboard payloads to Supabase. These handlers only
authenticate the owner, read those payloads, overlay live review state and accept review writes.
"""
from datetime import datetime, time as dtime, timedelta, timezone
import gzip
import json
import logging
from pathlib import Path
import re
import time
from urllib.parse import parse_qs

from . import auth
from .codec import unpack
from .demo import demo_payload
from .supabase import NotConfigured, Supabase, SupabaseError

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
VN = timezone(timedelta(hours=7))
STALE_AFTER = 180  # seconds without a publish while the market is open
MAX_BODY = 8192
READ_ONLY = "Bản công khai chỉ đọc. Đặt RADAR_PASSWORD và RADAR_SESSION_SECRET để bật đăng nhập và ghi rà soát."

PUBLIC_FILES = {"login.html": "text/html", "login.js": "text/javascript", "style.css": "text/css"}
PRIVATE_FILES = {"index.html": "text/html", "app.js": "text/javascript",
                 "events-ui.js": "text/javascript", "session-guard.js": "text/javascript", "monitor-ui.js": "text/javascript", "market-study.js": "text/javascript"}
SCOPE = re.compile(r"ALL|HOSE|HNX|UPCOM|index:[A-Za-z0-9_-]{1,30}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
EVENT_ID = re.compile(r"[a-f0-9]{32}")
REVIEW_KEYS = {"id", "state", "note", "revision", "fingerprint"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


class Response:
    def __init__(self, status=200, body=b"", mime="application/json", headers=None):
        self.status, self.body, self.mime = status, body, mime
        self.headers = list(headers or [])

    def all_headers(self):
        base = [("Content-Type", self.mime + "; charset=utf-8"), ("Content-Length", str(len(self.body))),
                ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                ("Content-Security-Policy", CSP), ("X-Frame-Options", "DENY"),
                ("Referrer-Policy", "no-referrer"), ("Cross-Origin-Resource-Policy", "same-origin"),
                ("Strict-Transport-Security", "max-age=63072000; includeSubDomains"),
                ("Permissions-Policy", "camera=(), microphone=(), geolocation=()")]
        return base + self.headers


def fail(status, message, headers=None):
    return Response(status, json.dumps({"error": message}, ensure_ascii=False).encode(), headers=headers)


def ok(payload):
    return Response(200, json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())


def parse_ts(text):
    """Postgres timestamptz → aware datetime, tolerant of fraction lengths and 'Z' (Python 3.8)."""
    text = text.replace("Z", "+00:00")
    text = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], text, count=1)
    return datetime.fromisoformat(text)


def market_open(now):
    local = now.astimezone(VN)
    return local.weekday() < 5 and dtime(9, 0) <= local.time() <= dtime(15, 5)


class Request:
    def __init__(self, method, route, query="", headers=None, body=b""):
        self.method, self.route, self.body = method, route, body
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.query = parse_qs(query, keep_blank_values=True, max_num_fields=8)

    def param(self, name, default=None):
        values = self.query.get(name)
        return values[0] if values else default


class App:
    def __init__(self, env, db=None, clock=time.time, sleep=time.sleep):
        self.env, self.clock, self.sleep = env, clock, sleep
        self.settings = auth.Settings(env)
        self.public = self.settings.public
        self._db = db

    @property
    def db(self):
        if self._db is None:
            try:
                self._db = Supabase.from_env(self.env)
            except ValueError:
                raise NotConfigured(503, "Supabase chưa được cấu hình.") from None
        return self._db

    # ---- helpers ---------------------------------------------------------------------
    def now(self):
        return datetime.fromtimestamp(self.clock(), timezone.utc)

    def session(self, request):
        return auth.verify(self.settings, auth.cookie_value(request.headers.get("cookie")), self.clock())

    @staticmethod
    def same_origin(request, required):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site":
            return False
        if origin is None:
            return not required
        allowed = {"https://" + host}
        if host.startswith(("localhost", "127.0.0.1")):
            allowed.add("http://" + host)
        return origin in allowed

    # ---- dispatch --------------------------------------------------------------------
    def handle(self, request):
        try:
            routes = {"web": self.web, "login": self.login, "logout": self.logout, "radar": self.radar,
                      "evaluation": self.evaluation, "holdings": self.holdings,
                      "event-audit": self.event_audit, "event-review": self.event_review}
            handler = routes.get(request.route)
            if handler is None:
                return fail(404, "Không tìm thấy chức năng.")
            return handler(request)
        except (ValueError, TypeError, KeyError):
            return fail(400, "Tham số hoặc dữ liệu không hợp lệ.")
        except NotConfigured:
            logging.error("Thiếu SUPABASE_URL hoặc SUPABASE_SERVICE_ROLE_KEY.")
            return fail(503, "Máy chủ chưa cấu hình Supabase (SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY).")
        except SupabaseError as error:
            logging.warning("Supabase: %s", error.status)
            return fail(503, "Dữ liệu tạm thời chưa sẵn sàng. Hãy thử lại.")

    def guard(self, request, write=False):
        """Return (signature, None) when allowed, else (None, error response)."""
        if self.public:
            # Open read-only mode: anyone may read published data, nobody may write.
            if write:
                return None, fail(403, READ_ONLY)
            if not self.same_origin(request, False):
                return None, fail(403, "Nguồn yêu cầu không hợp lệ.")
            return "", None
        if not self.settings.configured:
            return None, fail(503, "Máy chủ chưa cấu hình đăng nhập (RADAR_PASSWORD, RADAR_SESSION_SECRET).")
        if not self.same_origin(request, write):
            return None, fail(403, "Nguồn yêu cầu không hợp lệ.")
        signature = self.session(request)
        if not signature:
            return None, fail(401, "Cần đăng nhập.")
        if write and not auth.csrf_ok(self.settings, signature, request.headers.get("x-radar-token", "")):
            return None, fail(403, "Phiên không hợp lệ. Tải lại trang trước khi lưu.")
        return signature, None

    # ---- static files ----------------------------------------------------------------
    def web(self, request):
        name = request.param("f", "index.html")
        mime = PUBLIC_FILES.get(name) or PRIVATE_FILES.get(name)
        if request.method != "GET" or mime is None:
            return fail(404, "Không tìm thấy tệp.")
        if self.public:
            # No login screen when login is off.
            if name == "login.html":
                return Response(302, b"", "text/plain", [("Location", "/")])
            return Response(200, (WEB / name).read_bytes(), mime)
        if name in PRIVATE_FILES and not self.session(request):
            if name == "index.html":
                return Response(302, b"", "text/plain", [("Location", "/login")])
            return fail(401, "Cần đăng nhập.")
        if name == "login.html" and self.session(request):
            return Response(302, b"", "text/plain", [("Location", "/")])
        return Response(200, (WEB / name).read_bytes(), mime)

    # ---- login / logout --------------------------------------------------------------
    def login(self, request):
        if self.public:
            return fail(404, "Đăng nhập đang tắt: bản công khai chỉ đọc.")
        if request.method != "POST":
            return fail(405, "Chỉ chấp nhận POST.")
        if not self.settings.configured:
            return fail(503, "Máy chủ chưa cấu hình đăng nhập (RADAR_PASSWORD ≥ 12 ký tự, RADAR_SESSION_SECRET ≥ 32 ký tự).")
        if not self.same_origin(request, True):
            return fail(403, "Nguồn yêu cầu không hợp lệ.")
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json" \
                or not 0 < len(request.body) <= 1024:
            return fail(400, "Yêu cầu không hợp lệ.")
        body = json.loads(request.body)
        if not isinstance(body, dict) or set(body) != {"password"}:
            return fail(400, "Yêu cầu không hợp lệ.")
        if not auth.check_password(self.settings, body["password"]):
            self.sleep(1.0)  # slows online guessing; use a long random password as well
            return fail(401, "Sai mật khẩu.")
        cookie = auth.set_cookie(auth.issue(self.settings, self.clock()))
        return Response(200, b'{"ok":true}', headers=[("Set-Cookie", cookie)])

    def logout(self, request):
        return Response(200, b'{"ok":true}', headers=[("Set-Cookie", auth.set_cookie("", 0))])

    # ---- read APIs -------------------------------------------------------------------
    def radar(self, request):
        signature, error = self.guard(request)
        if error:
            return error
        if set(request.query) - {"source", "day", "scope", "exclude_noise"} or any(
                len(v) != 1 for v in request.query.values()):
            raise ValueError("parameter")
        source = request.param("source", "demo")
        day = request.param("day") or None
        scope = request.param("scope", "ALL")
        noise = request.param("exclude_noise", "0")
        if source not in {"demo", "ssi"} or not SCOPE.fullmatch(scope) or noise not in {"0", "1"}:
            raise ValueError("parameter")
        if day and not DAY.fullmatch(day):
            raise ValueError("day")
        flag = "true" if noise == "1" else "false"
        base = {"select": "payload_gz,day,updated_at", "source": "eq." + source, "scope": "eq." + scope,
                "noise": "eq." + flag, "limit": "1"}
        rows = []
        try:
            rows = self.db.select("radar_payloads", **dict(base, day="eq." + day)) if day else []
            if not rows:
                rows = self.db.select("radar_payloads", **dict(base, order="day.desc"))
        except SupabaseError:
            if source != "demo":
                raise
            logging.warning("Không đọc được bản mô phỏng đã xuất bản; dùng bản mô phỏng đi kèm.")
        if not rows:
            if source == "demo":
                # Never leave the page empty: fall back to the sample session shipped with the deployment.
                payload = demo_payload()
                if payload is not None:
                    payload["cloud"] = {"published_at": None, "public": self.public, "bundled": True}
                    payload["csrf_token"] = "" if self.public else auth.csrf_token(self.settings, signature)
                    if self.public:
                        self.redact(payload)
                    return self.pack(payload, request)
            return fail(404 if source == "demo" else 503,
                        "Chưa có dữ liệu được xuất bản. Hãy chạy bộ thu hoặc publish.py.")
        row = rows[0]
        payload = unpack(row["payload_gz"])
        published = parse_ts(row["updated_at"])
        if source == "ssi" and market_open(self.now()) and (self.now() - published).total_seconds() > STALE_AFTER:
            payload["state"] = "stale"
        payload["cloud"] = {"published_at": row["updated_at"], "public": self.public}
        payload["csrf_token"] = "" if self.public else auth.csrf_token(self.settings, signature)
        self.overlay_reviews(payload, source, row["day"])
        if self.public:
            self.redact(payload)
        return self.pack(payload, request)

    @staticmethod
    def redact(payload):
        """An open deployment must not reveal the owner's watchlist, thresholds or review notes."""
        monitor = payload.get("monitor")
        if isinstance(monitor, dict):
            monitor["preferences"] = {"symbols": [], "min_net": 1e9, "min_ratio": .2, "min_coverage": .6,
                                      "enabled": False, "revision": 0, "updated_at": None}
            for alert in monitor.get("alerts", []):
                alert["watched"] = False
        for event in payload.get("events", []):
            if isinstance(event.get("review"), dict):
                event["review"]["note"] = ""

    def overlay_reviews(self, payload, source, day):
        """Reviews live in Supabase, so show their current state rather than the published one."""
        if not payload.get("events"):
            return
        try:
            saved = {r["event_id"]: r for r in self.db.select(
                "event_reviews", select="event_id,state,note,revision,fingerprint,updated_at,radar_events!inner(day,source)",
                **{"radar_events.day": "eq." + day, "radar_events.source": "eq." + source})}
        except SupabaseError:
            return
        for event in payload["events"]:
            review = saved.get(event["id"])
            event["review"] = {"state": review["state"], "note": review["note"], "revision": review["revision"],
                               "updated_at": review["updated_at"],
                               "evidence_changed": review["fingerprint"] != event["fingerprint"]} if review else \
                {"state": "new", "note": "", "revision": 0, "updated_at": None, "evidence_changed": False}

    @staticmethod
    def pack(payload, request):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if "gzip" in request.headers.get("accept-encoding", ""):
            # A Vercel function response is capped at 4.5 MB; a full-market session is several MB of JSON.
            return Response(200, gzip.compress(body, 5, mtime=0),
                            headers=[("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding")])
        return Response(200, body)

    def evaluation(self, request):
        _, error = self.guard(request)
        if error:
            return error
        if set(request.query) - {"scope", "last", "top", "exclude_noise"}:
            raise ValueError("parameter")
        scope = request.param("scope", "ALL")
        top = int(request.param("top", "20"))
        if not SCOPE.fullmatch(scope) or request.param("exclude_noise", "0") not in {"0", "1"} \
                or not 1 <= int(request.param("last", "20")) <= 60 or not 1 <= top <= 200:
            raise ValueError("parameter")
        flag = "true" if request.param("exclude_noise", "0") == "1" else "false"
        rows = self.db.select("radar_evaluations", select="payload", scope="eq." + scope, noise="eq." + flag, limit="1")
        return ok(rows[0]["payload"] if rows else {"days": [], "events": 0, "top_k": top, "horizons": {}})

    def holdings(self, request):
        _, error = self.guard(request)
        if error:
            return error
        symbol = request.param("symbol", "").strip().upper()
        if set(request.query) - {"symbol"} or not re.fullmatch(r"[A-Z0-9]{1,12}", symbol):
            raise ValueError("symbol")
        from analysis_tools import context_data, holdings_for
        try:
            return ok(holdings_for(context_data(), symbol))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return fail(422, "Không đọc được dữ liệu công bố.")

    def event_audit(self, request):
        _, error = self.guard(request)
        if error:
            return error
        if self.public:
            return fail(403, "Bản công khai không hiển thị nhật ký rà soát.")
        identity = request.param("id", "")
        if set(request.query) != {"id"} or not EVENT_ID.fullmatch(identity):
            raise ValueError("id")
        return ok(self.db.select("event_audit", select="old_state,new_state,note,revision,at",
                                 event_id="eq." + identity, order="id.desc", limit="30"))

    # ---- write API -------------------------------------------------------------------
    def event_review(self, request):
        if request.method != "POST":
            return fail(405, "Chỉ chấp nhận POST.")
        _, error = self.guard(request, write=True)
        if error:
            return error
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return fail(415, "Yêu cầu cần JSON.")
        if not 0 < len(request.body) <= MAX_BODY:
            return fail(413, "Nội dung quá dài hoặc trống.")
        body = json.loads(request.body)
        if not isinstance(body, dict) or set(body) != REVIEW_KEYS:
            raise ValueError("body")
        if not isinstance(body["id"], str) or not EVENT_ID.fullmatch(body["id"]) \
                or not isinstance(body["state"], str) or not isinstance(body["fingerprint"], str) \
                or not isinstance(body["note"], str) or type(body["revision"]) is not int or body["revision"] < 0:
            raise ValueError("body")
        try:
            result = self.db.rpc("review_event", {"p_id": body["id"], "p_state": body["state"], "p_note": body["note"],
                                                  "p_revision": body["revision"], "p_fingerprint": body["fingerprint"]})
        except SupabaseError as error:
            if error.status in {400, 404, 409}:
                return fail(error.status, error.message)
            raise
        return ok(result)
