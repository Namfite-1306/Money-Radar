"""Vercel handlers, password session, Supabase client and the publisher, all against fakes."""
from datetime import datetime, timedelta, timezone
import gzip
import json
import unittest

from cloud import auth
from cloud.codec import pack, unpack
from cloud.handlers import App, Request, parse_ts
from cloud.supabase import Supabase, SupabaseError, valid_url
from publish import Publisher

UTC = timezone.utc
PASSWORD = "correct horse battery staple"
SECRET = "s" * 40
ENV = {"RADAR_PASSWORD": PASSWORD, "RADAR_SESSION_SECRET": SECRET}
MONDAY_1000_VN = datetime(2026, 11, 9, 3, 0, tzinfo=UTC)          # 10:00 in Vietnam
SATURDAY = datetime(2026, 11, 14, 3, 0, tzinfo=UTC)
EVENT = {"id": "a" * 32, "fingerprint": "fp1", "source": "ssi", "day": "2026-11-09", "board": "HOSE",
         "symbol": "HPG", "slot": "09:30", "evidence": {"net": 1}, "review": {"state": "new"}}


def payload(**extra):
    base = {"source": "ssi", "day": "2026-11-09", "days": ["2026-11-09", "2026-11-06"], "rows": [], "state": "receiving",
            "scopes": [{"key": "ALL"}, {"key": "index:VN30"}, {"key": "index:VN100"}], "scope": {"key": "ALL"},
            "events": [dict(EVENT)], "csrf_token": "local-token"}
    base.update(extra)
    return base


class FakeDB:
    def __init__(self):
        self.payloads, self.reviews, self.calls, self.failure = [], [], [], None

    def select(self, table, **params):
        self.calls.append((table, params))
        if self.failure:
            raise self.failure
        if table == "radar_payloads":
            rows = [r for r in self.payloads if all(
                r[key] == params[key][3:] for key in ("source", "scope") if key in params) and (
                "day" not in params or r["day"] == params["day"][3:])]
            return sorted(rows, key=lambda r: r["day"], reverse=True)[:1]
        if table == "event_reviews":
            return self.reviews
        if table == "radar_evaluations":
            return [{"payload": {"days": ["d"], "events": 3, "top_k": 20, "horizons": {}}}]
        return []

    def rpc(self, name, payload_):
        self.calls.append((name, payload_))
        if self.failure:
            raise self.failure
        return {"state": payload_["p_state"], "revision": payload_["p_revision"] + 1}

    def add(self, body, day="2026-11-09", updated="2026-11-09T02:59:30+00:00", source="ssi", scope="ALL"):
        text, size, digest = pack(body)
        self.payloads.append({"source": source, "day": day, "scope": scope, "noise": False,
                              "payload_gz": text, "updated_at": updated})


def make(now=MONDAY_1000_VN, env=ENV):
    db = FakeDB()
    sleeps = []
    return App(env, db, clock=lambda: now.timestamp(), sleep=sleeps.append), db, sleeps


def req(app, route, method="GET", query="", headers=None, body=b"", cookie=None, token=None, origin=True):
    headers = dict(headers or {})
    headers.setdefault("Host", "radar.example.app")
    if origin and method == "POST":
        headers.setdefault("Origin", "https://radar.example.app")
    if cookie:
        headers["Cookie"] = auth.COOKIE + "=" + cookie
    if token:
        headers["X-Radar-Token"] = token
    if isinstance(body, (dict, list)):
        body = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    return app.handle(Request(method, route, query, headers, body))


def login(app):
    response = req(app, "login", "POST", body={"password": PASSWORD})
    cookie = dict(response.headers)["Set-Cookie"].split(";")[0].split("=", 1)[1]
    return response, cookie


def body(response):
    data = response.body
    if dict(response.headers).get("Content-Encoding") == "gzip":
        data = gzip.decompress(data)
    return json.loads(data)


class AuthTests(unittest.TestCase):
    def test_unconfigured_server_refuses_everything(self):
        # Login is off only when NEITHER setting exists; a partial or weak setup must fail closed.
        for env in ({"RADAR_PASSWORD": "short", "RADAR_SESSION_SECRET": SECRET},
                    {"RADAR_PASSWORD": PASSWORD, "RADAR_SESSION_SECRET": "tiny"},
                    {"RADAR_PASSWORD": PASSWORD}, {"RADAR_SESSION_SECRET": SECRET}):
            app, _, _ = make(env=env)
            self.assertEqual(req(app, "login", "POST", body={"password": PASSWORD}).status, 503)
            self.assertEqual(req(app, "radar").status, 503)

    def test_wrong_password_is_slowed_and_rejected(self):
        app, _, sleeps = make()
        self.assertEqual(req(app, "login", "POST", body={"password": "wrong"}).status, 401)
        self.assertEqual(sleeps, [1.0])
        self.assertEqual(req(app, "login", "POST", body={"password": 5}).status, 401)
        self.assertEqual(req(app, "login", "POST", body={"password": PASSWORD, "x": 1}).status, 400)
        self.assertEqual(req(app, "login", "GET").status, 405)

    def test_login_sets_a_hardened_cookie_and_cross_origin_login_is_refused(self):
        app, _, _ = make()
        response, cookie = login(app)
        header = dict(response.headers)["Set-Cookie"]
        for flag in ("HttpOnly", "Secure", "SameSite=Strict"):
            self.assertIn(flag, header)
        self.assertTrue(auth.verify(app.settings, cookie, MONDAY_1000_VN.timestamp()))
        evil = req(app, "login", "POST", body={"password": PASSWORD}, headers={"Origin": "https://evil.example"})
        self.assertEqual(evil.status, 403)

    def test_cookies_expire_and_cannot_be_forged(self):
        settings = auth.Settings(ENV)
        cookie = auth.issue(settings, 1_000)
        self.assertTrue(auth.verify(settings, cookie, 1_000 + 60))
        self.assertIsNone(auth.verify(settings, cookie, 1_000 + auth.TTL + 1))
        expiry, nonce, signature = cookie.split(".")
        self.assertIsNone(auth.verify(settings, ".".join([str(int(expiry) + 99999), nonce, signature]), 1_000))
        self.assertIsNone(auth.verify(auth.Settings({**ENV, "RADAR_SESSION_SECRET": "t" * 40}), cookie, 1_000))
        self.assertIsNone(auth.verify(settings, "garbage", 1_000))

    def test_every_api_needs_a_session(self):
        app, _, _ = make()
        for route, query in (("radar", "source=ssi"), ("evaluation", ""), ("holdings", "symbol=HPG"),
                             ("event-audit", "id=" + "a" * 32)):
            self.assertEqual(req(app, route, query=query).status, 401, route)


def public_payload():
    item = payload()
    item["monitor"] = {"preferences": {"symbols": ["HPG", "FPT"], "min_net": 5e9, "min_ratio": .4, "min_coverage": .9,
                                       "enabled": True, "revision": 7, "updated_at": "x"},
                       "alerts": [{"symbol": "HPG", "watched": True}], "stocks": [], "catalog": []}
    return item


class PublicModeTests(unittest.TestCase):
    """No RADAR_PASSWORD / RADAR_SESSION_SECRET: an open, read-only dashboard that hides personal data."""

    def setUp(self):
        self.app, self.db, _ = make(env={})
        self.db.add(public_payload())

    def test_pages_are_open_and_there_is_no_login_screen(self):
        self.assertTrue(self.app.public)
        for name in ("index.html", "app.js", "events-ui.js", "monitor-ui.js", "market-study.js", "style.css"):
            self.assertEqual(req(self.app, "web", query="f=" + name).status, 200, name)
        redirect = req(self.app, "web", query="f=login.html")
        self.assertEqual((redirect.status, dict(redirect.headers)["Location"]), (302, "/"))
        self.assertEqual(req(self.app, "login", "POST", body={"password": PASSWORD}).status, 404)
        self.assertEqual(req(self.app, "web", query="f=../app.py").status, 404)

    def test_data_is_readable_without_a_session(self):
        data = body(req(self.app, "radar", query="source=ssi"))
        self.assertEqual(data["day"], "2026-11-09")
        self.assertEqual(data["csrf_token"], "")
        self.assertTrue(data["cloud"]["public"])
        self.assertEqual(req(self.app, "evaluation", query="scope=ALL").status, 200)
        self.assertEqual(req(self.app, "holdings", query="symbol=HPG").status, 200)

    def test_watchlist_thresholds_and_review_notes_are_not_published(self):
        self.db.reviews = [{"event_id": EVENT["id"], "state": "verified", "note": "ghi chú riêng tư", "revision": 2,
                            "fingerprint": "fp1", "updated_at": "2026-11-09T03:00:00+00:00"}]
        response = req(self.app, "radar", query="source=ssi")
        self.assertNotIn("riêng tư".encode(), response.body)
        data = body(response)
        self.assertEqual(data["monitor"]["preferences"]["symbols"], [])
        self.assertFalse(data["monitor"]["preferences"]["enabled"])
        self.assertFalse(data["monitor"]["alerts"][0]["watched"])
        review = data["events"][0]["review"]
        self.assertEqual((review["state"], review["note"]), ("verified", ""))
        self.assertNotIn("HPG, FPT", response.body.decode())

    def test_nothing_can_be_written_and_the_audit_log_is_hidden(self):
        review = {"id": "a" * 32, "state": "reviewing", "note": "x", "revision": 0, "fingerprint": "fp1"}
        for headers in ({}, {"Origin": "https://radar.example.app"}):
            response = req(self.app, "event-review", "POST", body=review, headers=headers)
            self.assertEqual(response.status, 403)
            self.assertIn("chỉ đọc", body(response)["error"])
        self.assertFalse([c for c in self.db.calls if c[0] == "review_event"])
        self.assertEqual(req(self.app, "event-audit", query="id=" + "a" * 32).status, 403)

    def test_cross_site_reads_are_still_refused_and_stale_data_is_still_flagged(self):
        evil = req(self.app, "radar", query="source=ssi", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(evil.status, 403)
        stale_app, stale_db, _ = make(env={})
        stale_db.add(public_payload(), updated="2026-11-09T02:50:00+00:00")
        self.assertEqual(body(req(stale_app, "radar", query="source=ssi"))["state"], "stale")

    def test_a_password_turns_login_back_on(self):
        guarded, _, _ = make()
        self.assertFalse(guarded.public)
        self.assertEqual(req(guarded, "radar", query="source=ssi").status, 401)


class SampleSessionTests(unittest.TestCase):
    """The page must never open empty: with nothing published, or no database at all, it shows a labelled sample."""

    def test_sample_is_served_when_supabase_is_not_configured_and_ssi_is_a_clear_503(self):
        app = App({})                                   # no Supabase env, no injected database
        demo = req(app, "radar", query="source=demo")
        data = body(demo)
        self.assertEqual(demo.status, 200)
        self.assertEqual((data["state"], data["source"]), ("demo", "demo"))
        self.assertTrue(data["rows"] and data["monitor"]["stocks"] and data["events"])
        self.assertTrue(data["cloud"]["bundled"])
        live = req(app, "radar", query="source=ssi")
        self.assertEqual(live.status, 503)
        self.assertIn("SUPABASE_URL", body(live)["error"])      # not the misleading "bad parameter" 400

    def test_sample_covers_a_supabase_outage_and_empty_tables_but_published_data_wins(self):
        app, db, _ = make(env={})
        self.assertTrue(body(req(app, "radar", query="source=demo"))["cloud"]["bundled"])
        db.add(public_payload(), source="demo")
        self.assertNotIn("bundled", body(req(app, "radar", query="source=demo"))["cloud"])
        broken, broken_db, _ = make(env={})
        broken_db.failure = SupabaseError(500, "down")
        self.assertTrue(body(req(broken, "radar", query="source=demo"))["cloud"]["bundled"])
        self.assertEqual(req(broken, "radar", query="source=ssi").status, 503)

    def test_sample_holds_no_local_or_personal_data_and_has_the_shape_the_page_needs(self):
        from cloud.demo import demo_payload
        sample = demo_payload()
        self.assertEqual(sample["monitor"]["preferences"]["symbols"], [])
        self.assertFalse(sample["monitor"]["preferences"]["enabled"])
        self.assertEqual(sample["csrf_token"], "")
        self.assertIsNone(sample["pipeline"]["feed"])
        self.assertIsInstance(sample["pipeline"]["catalog"], dict)   # the page iterates over it
        for event in sample["events"]:
            self.assertEqual(event["review"]["state"], "new")

    def test_sample_keys_match_a_freshly_built_payload(self):
        import build_demo_payload
        from cloud.demo import demo_payload
        self.assertEqual(set(demo_payload()), set(build_demo_payload.build()),
                         "Run python build_demo_payload.py and commit cloud/demo_session.json.gz")


class WebTests(unittest.TestCase):
    def test_index_redirects_to_login_and_private_assets_are_hidden(self):
        app, _, _ = make()
        redirect = req(app, "web", query="f=index.html")
        self.assertEqual((redirect.status, dict(redirect.headers)["Location"]), (302, "/login"))
        self.assertEqual(req(app, "web", query="f=app.js").status, 401)
        self.assertEqual(req(app, "web", query="f=login.html").status, 200)
        self.assertEqual(req(app, "web", query="f=style.css").status, 200)

    def test_signed_in_user_gets_the_app_and_cannot_read_other_files(self):
        app, _, _ = make()
        _, cookie = login(app)
        self.assertIn(b"session-guard.js", req(app, "web", query="f=index.html", cookie=cookie).body)
        self.assertEqual(req(app, "web", query="f=app.js", cookie=cookie).status, 200)
        for name in ("../app.py", "..%2F.env", "radar.py", "index.html/../../.env"):
            self.assertEqual(req(app, "web", query="f=" + name, cookie=cookie).status, 404, name)
        self.assertEqual(req(app, "web", query="f=login.html", cookie=cookie).status, 302)


class RadarTests(unittest.TestCase):
    def test_latest_day_is_served_when_the_requested_day_is_not_published(self):
        app, db, _ = make()
        db.add(payload())
        _, cookie = login(app)
        result = body(req(app, "radar", query="source=ssi&day=2026-10-01", cookie=cookie))
        self.assertEqual(result["day"], "2026-11-09")
        self.assertEqual(result["csrf_token"], auth.csrf_token(app.settings, auth.verify(
            app.settings, cookie, MONDAY_1000_VN.timestamp())))

    def test_missing_payload_is_a_clear_error(self):
        app, _, _ = make()
        _, cookie = login(app)
        self.assertEqual(req(app, "radar", query="source=ssi", cookie=cookie).status, 503)
        # nothing published for the simulation either: the bundled sample keeps the page from being empty
        sample = req(app, "radar", query="source=demo", cookie=cookie)
        self.assertEqual(sample.status, 200)
        self.assertTrue(body(sample)["cloud"]["bundled"])

    def test_stale_publication_is_flagged_only_during_market_hours(self):
        old = "2026-11-09T02:50:00+00:00"
        app, db, _ = make()
        db.add(payload(), updated=old)
        _, cookie = login(app)
        self.assertEqual(body(req(app, "radar", query="source=ssi", cookie=cookie))["state"], "stale")
        fresh_app, fresh_db, _ = make()
        fresh_db.add(payload())
        _, cookie = login(fresh_app)
        self.assertEqual(body(req(fresh_app, "radar", query="source=ssi", cookie=cookie))["state"], "receiving")
        weekend, wdb, _ = make(SATURDAY)
        wdb.add(payload(), updated=old)
        _, cookie = login(weekend)
        self.assertEqual(body(req(weekend, "radar", query="source=ssi", cookie=cookie))["state"], "receiving")

    def test_live_review_state_overrides_the_published_one(self):
        app, db, _ = make()
        db.add(payload())
        db.reviews = [{"event_id": EVENT["id"], "state": "verified", "note": "ok", "revision": 3,
                       "fingerprint": "different", "updated_at": "2026-11-09T03:00:00+00:00"}]
        _, cookie = login(app)
        review = body(req(app, "radar", query="source=ssi", cookie=cookie))["events"][0]["review"]
        self.assertEqual((review["state"], review["revision"], review["evidence_changed"]), ("verified", 3, True))
        db.reviews = []
        review = body(req(app, "radar", query="source=ssi", cookie=cookie))["events"][0]["review"]
        self.assertEqual((review["state"], review["revision"]), ("new", 0))

    def test_review_lookup_failure_degrades_to_the_published_state(self):
        app, db, _ = make()
        db.add(payload())
        _, cookie = login(app)
        original = db.select

        def flaky(table, **params):
            if table == "event_reviews":
                raise SupabaseError(500, "boom")
            return original(table, **params)
        db.select = flaky
        self.assertEqual(req(app, "radar", query="source=ssi", cookie=cookie).status, 200)

    def test_gzip_is_used_when_accepted_and_input_is_validated(self):
        app, db, _ = make()
        db.add(payload())
        _, cookie = login(app)
        zipped = req(app, "radar", query="source=ssi", cookie=cookie, headers={"Accept-Encoding": "gzip, br"})
        self.assertEqual(dict(zipped.headers)["Content-Encoding"], "gzip")
        for query in ("source=evil", "scope=../x", "day=nope", "exclude_noise=2", "x=1", "source=ssi&source=demo"):
            self.assertEqual(req(app, "radar", query=query, cookie=cookie).status, 400, query)

    def test_database_outage_is_a_503_without_details(self):
        app, db, _ = make()
        db.failure = SupabaseError(500, "secret internal detail")
        _, cookie = login(app)
        response = req(app, "radar", query="source=ssi", cookie=cookie)
        self.assertEqual(response.status, 503)
        self.assertNotIn(b"secret", response.body)

    def test_evaluation_and_audit_endpoints(self):
        app, db, _ = make()
        _, cookie = login(app)
        self.assertEqual(body(req(app, "evaluation", query="scope=ALL", cookie=cookie))["events"], 3)
        self.assertEqual(req(app, "evaluation", query="top=999", cookie=cookie).status, 400)
        self.assertEqual(req(app, "event-audit", query="id=" + "a" * 32, cookie=cookie).status, 200)
        self.assertEqual(req(app, "event-audit", query="id=zz", cookie=cookie).status, 400)
        self.assertEqual(req(app, "holdings", query="symbol=%3Cscript%3E", cookie=cookie).status, 400)


class ReviewWriteTests(unittest.TestCase):
    def setUp(self):
        self.app, self.db, _ = make()
        _, self.cookie = login(self.app)
        signature = auth.verify(self.app.settings, self.cookie, MONDAY_1000_VN.timestamp())
        self.token = auth.csrf_token(self.app.settings, signature)
        self.body = {"id": "a" * 32, "state": "reviewing", "note": "x", "revision": 0, "fingerprint": "fp1"}

    def post(self, **overrides):
        options = {"cookie": self.cookie, "token": self.token, "body": self.body}
        options.update(overrides)
        return req(self.app, "event-review", "POST", **options)

    def test_valid_review_reaches_the_database_function(self):
        response = self.post()
        self.assertEqual((response.status, body(response)["revision"]), (200, 1))
        self.assertEqual(self.db.calls[-1][0], "review_event")
        self.assertEqual(self.db.calls[-1][1]["p_fingerprint"], "fp1")

    def test_csrf_origin_and_session_are_enforced(self):
        self.assertEqual(self.post(token=None).status, 403)
        self.assertEqual(self.post(token="x" * 43).status, 403)
        self.assertEqual(self.post(cookie=None).status, 401)
        self.assertEqual(self.post(headers={"Origin": "https://evil.example"}).status, 403)
        self.assertEqual(self.post(origin=False).status, 403)
        self.assertFalse([c for c in self.db.calls if c[0] == "review_event"])

    def test_malformed_bodies_are_rejected_before_the_database(self):
        for bad in ({**self.body, "revision": True}, {**self.body, "revision": -1}, {**self.body, "id": "nope"},
                    {**self.body, "extra": 1}, {"id": "a" * 32}, [], {**self.body, "note": None}):
            self.assertEqual(self.post(body=bad).status, 400, bad)
        self.assertEqual(self.post(body=b"x" * 9000, headers={"Content-Type": "application/json"}).status, 413)
        self.assertEqual(self.post(headers={"Content-Type": "text/plain"}).status, 415)
        self.assertFalse([c for c in self.db.calls if c[0] == "review_event"])

    def test_database_conflicts_keep_their_status_and_message(self):
        for status in (400, 404, 409):
            self.db.failure = SupabaseError(status, "Sự kiện đã thay đổi.")
            response = self.post()
            self.assertEqual((response.status, body(response)["error"]), (status, "Sự kiện đã thay đổi."))
        self.db.failure = SupabaseError(500, "internal")
        self.assertEqual(self.post().status, 503)


class DeploymentWiringTests(unittest.TestCase):
    """A page asset without a rewrite or allow-list entry 404s on Vercel and takes the whole UI down."""

    def test_every_asset_a_page_loads_is_routed_and_allow_listed(self):
        import re
        from pathlib import Path
        from cloud.handlers import PRIVATE_FILES, PUBLIC_FILES
        root = Path(__file__).resolve().parent
        rewrites = {r["source"]: r["destination"] for r in json.loads((root / "vercel.json").read_text())["rewrites"]}
        for page in ("index.html", "login.html"):
            html = (root / "web" / page).read_text(encoding="utf-8")
            for path in re.findall(r'(?:src|href)="(/[^"]+\.(?:js|css))"', html):
                name = path.lstrip("/")
                self.assertIn(name, {**PUBLIC_FILES, **PRIVATE_FILES}, path + " is not served by the web function")
                self.assertEqual(rewrites.get(path), "/api/web?f=" + name, path + " has no Vercel rewrite")
                self.assertTrue((root / "web" / name).is_file(), path)

    def test_local_server_serves_the_same_assets(self):
        import app
        from cloud.handlers import PRIVATE_FILES, PUBLIC_FILES
        local = {filename for filename, _ in app.ASSETS.values()}
        served = set(PRIVATE_FILES) | set(PUBLIC_FILES)
        self.assertEqual({n for n in served if n not in {"login.html", "login.js"}}, local)


class ClientTests(unittest.TestCase):
    def test_url_validation(self):
        self.assertTrue(valid_url("https://abc.supabase.co"))
        for url in ("http://abc.supabase.co", "https://abc.supabase.co/rest/v1", "ftp://x", "", "https://"):
            self.assertFalse(valid_url(url), url)
        with self.assertRaises(ValueError):
            Supabase("http://evil.example", "k" * 30)
        with self.assertRaises(ValueError):
            Supabase("https://abc.supabase.co", "")

    def test_requests_carry_the_key_and_encode_filters(self):
        seen = {}

        class Opener:
            def open(self, request, timeout=None):
                seen["url"], seen["headers"], seen["data"] = request.full_url, dict(request.header_items()), request.data

                class Reply:
                    def __enter__(self_):
                        return self_

                    def __exit__(self_, *a):
                        return False

                    def read(self_):
                        return b"[]"
                return Reply()
        client = Supabase("https://abc.supabase.co", "k" * 30, opener=Opener())
        client.select("radar_payloads", scope="eq.index:VN30", day="eq.2026-11-09")
        self.assertIn("scope=eq.index%3AVN30", seen["url"])
        self.assertEqual(seen["headers"]["Apikey"], "k" * 30)
        client.upsert("radar_events", [{"id": "1"}], "id")
        self.assertIn("on_conflict=id", seen["url"])
        self.assertEqual(seen["headers"]["Prefer"], "resolution=merge-duplicates,return=minimal")
        with self.assertRaises(ValueError):
            client.delete("radar_payloads")

    def test_codec_round_trip_and_timestamp_parsing(self):
        data = {"rows": [{"a": 1}] * 500, "text": "tiếng Việt"}
        text, size, digest = pack(data)
        self.assertEqual(unpack(text), data)
        self.assertEqual(pack(data)[2], digest)
        self.assertLess(size, 500)
        self.assertEqual(parse_ts("2026-11-09T02:59:30.12+00:00"), datetime(2026, 11, 9, 2, 59, 30, 120000, tzinfo=UTC))
        self.assertEqual(parse_ts("2026-11-09T02:59:30Z").hour, 2)


class WriteDB(FakeDB):
    def __init__(self):
        super().__init__()
        self.rows = {}

    def upsert(self, table, rows, on_conflict, ignore_duplicates=False):
        self.rows.setdefault(table, []).extend(rows)

    def delete(self, table, **filters):
        self.calls.append(("delete", table, filters))


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.db = WriteDB()
        self.runs = []

        def dashboard(source, day, scope, noise):
            self.runs.append((source, day, scope, noise))
            return payload(source=source, scope={"key": scope}, day=day or "2026-11-09")
        self.publisher = Publisher(self.db, ["ALL", "index:VN30"], dashboard=dashboard,
                                   evaluate=lambda scope, last, top, noise: {"days": [], "events": 0, "top_k": top, "horizons": {}})

    def test_payload_is_compressed_scrubbed_and_limited_to_published_scopes(self):
        self.publisher.publish_payload("ssi", "ALL", False)
        row = self.db.rows["radar_payloads"][0]
        stored = unpack(row["payload_gz"])
        self.assertEqual(stored["csrf_token"], "")
        self.assertEqual([s["key"] for s in stored["scopes"]], ["ALL", "index:VN30"])
        self.assertEqual((row["source"], row["day"], row["scope"], row["noise"]), ("ssi", "2026-11-09", "ALL", False))

    def test_events_are_mirrored_once_until_their_evidence_changes(self):
        self.publisher.publish_payload("ssi", "ALL", False)
        self.publisher.publish_payload("ssi", "ALL", True)
        self.assertEqual(len(self.db.rows["radar_events"]), 1)
        self.assertEqual(len(self.db.rows["event_evidence_versions"]), 1)
        self.publisher.fingerprints[EVENT["id"]] = "old"
        self.publisher.publish_payload("ssi", "ALL", False)
        self.assertEqual(len(self.db.rows["radar_events"]), 2)

    def test_unchanged_payloads_are_skipped_unless_forced_for_the_heartbeat(self):
        self.publisher.publish_payload("ssi", "ALL", False)
        self.publisher.publish_payload("ssi", "ALL", False)
        self.assertEqual(len(self.db.rows["radar_payloads"]), 1)
        self.publisher.publish_payload("ssi", "ALL", False, force=True)
        self.assertEqual(len(self.db.rows["radar_payloads"]), 2)

    def test_empty_sessions_publish_nothing(self):
        self.publisher.dashboard = lambda *a: payload(day=None)
        self.assertIsNone(self.publisher.publish_payload("ssi", "ALL", False))
        self.assertNotIn("radar_payloads", self.db.rows)

    def test_cycle_publishes_history_once_then_only_the_latest(self):
        first = self.publisher.cycle(MONDAY_1000_VN)
        self.assertGreater(first["history"], 0)
        self.assertGreater(first["evaluation"], 0)
        history_runs = [r for r in self.runs if r[1] == "2026-11-06"]
        self.assertTrue(history_runs)
        self.runs.clear()
        second = self.publisher.cycle(MONDAY_1000_VN + timedelta(minutes=2))
        self.assertEqual((second["history"], second["evaluation"]), (0, 0))
        self.assertFalse([r for r in self.runs if r[1] == "2026-11-06"])
        self.assertEqual(self.publisher.cycle(MONDAY_1000_VN + timedelta(minutes=31))["evaluation"], 4)

    def test_cloud_failures_are_counted_and_never_raised(self):
        def boom(*args, **kwargs):
            raise SupabaseError(500, "down")
        self.db.upsert = boom
        summary = self.publisher.cycle(MONDAY_1000_VN)
        self.assertEqual(summary["payloads"], 0)
        self.assertGreater(self.publisher.errors, 0)


if __name__ == "__main__":
    unittest.main()
