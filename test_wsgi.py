"""The WSGI entrypoint answers by URL path, so it works when Vercel sends every request to index.py."""
import io
import json
import unittest
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

import index
from cloud import wsgi
from cloud.handlers import App
from test_cloud import ENV, PASSWORD, FakeDB, payload


def call(app, method, path, query="", headers=None, body=b""):
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
               "wsgi.input": io.BytesIO(body), "CONTENT_LENGTH": str(len(body))}
    setup_testing_defaults(environ)
    environ["HTTP_HOST"] = "radar.example.app"
    for key, value in (headers or {}).items():
        if key.lower() == "content-type":
            environ["CONTENT_TYPE"] = value
        else:
            environ["HTTP_" + key.upper().replace("-", "_")] = value
    seen = {}

    def start_response(status, response_headers):
        seen["status"], seen["headers"] = status, dict(response_headers)
    with patch.object(wsgi, "application_state", lambda: app):
        data = b"".join(wsgi.application(environ, start_response))
    return int(seen["status"].split()[0]), seen["headers"], data


class WsgiTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.app = App(ENV, self.db, clock=lambda: 1_800_000_000, sleep=lambda s: None)

    def login(self):
        origin = {"Origin": "https://radar.example.app", "Content-Type": "application/json"}
        status, headers, _ = call(self.app, "POST", "/api/login", headers=origin,
                                  body=json.dumps({"password": PASSWORD}).encode())
        self.assertEqual(status, 200)
        return headers["Set-Cookie"].split(";")[0]

    def test_vercel_entrypoint_is_a_wsgi_callable(self):
        self.assertIs(index.app, wsgi.application)
        self.assertTrue(callable(index.app))

    def test_pages_and_assets_resolve_by_path(self):
        status, headers, _ = call(self.app, "GET", "/")
        self.assertEqual((status, headers["Location"]), (302, "/login"))
        self.assertEqual(call(self.app, "GET", "/login")[0], 200)
        self.assertEqual(call(self.app, "GET", "/style.css")[0], 200)
        self.assertEqual(call(self.app, "GET", "/app.js")[0], 401)
        cookie = self.login()
        status, _, body = call(self.app, "GET", "/", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertIn(b"session-guard.js", body)
        self.assertEqual(call(self.app, "GET", "/monitor-ui.js", headers={"Cookie": cookie})[0], 200)

    def test_api_routes_resolve_and_keep_their_security_rules(self):
        self.assertEqual(call(self.app, "GET", "/api/radar", "source=ssi")[0], 401)
        cookie = self.login()
        self.db.add(payload())
        status, _, body = call(self.app, "GET", "/api/radar", "source=ssi", {"Cookie": cookie})
        self.assertEqual((status, json.loads(body)["day"]), (200, "2026-11-09"))
        # the rewritten form Vercel uses for pages is accepted too
        self.assertEqual(call(self.app, "GET", "/api/web", "f=login.js")[0], 200)

    def test_unknown_paths_and_traversal_are_404(self):
        for path in ("/nope", "/api/", "/api/a/b", "/../app.py", "/app.py", "/.env", "/data/radar-ssi.sqlite3"):
            self.assertEqual(call(self.app, "GET", path)[0], 404, path)

    def test_post_bodies_and_headers_reach_the_handlers(self):
        origin = {"Origin": "https://radar.example.app", "Content-Type": "application/json"}
        status, _, body = call(self.app, "POST", "/api/login", headers=origin, body=b'{"password":"wrong-password-xx"}')
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body)["error"], "Sai mật khẩu.")
        status, _, _ = call(self.app, "POST", "/api/login", headers={"Origin": "https://evil.example",
                            "Content-Type": "application/json"}, body=json.dumps({"password": PASSWORD}).encode())
        self.assertEqual(status, 403)

    def test_open_deployment_serves_the_dashboard_without_login(self):
        open_app = App({}, self.db, clock=lambda: 1_800_000_000, sleep=lambda s: None)
        self.db.add(payload())
        self.assertEqual(call(open_app, "GET", "/")[0], 200)
        self.assertEqual(call(open_app, "GET", "/login")[0], 302)
        self.assertEqual(call(open_app, "GET", "/api/radar", "source=ssi")[0], 200)
        status, _, body = call(open_app, "POST", "/api/event-review", headers={
            "Origin": "https://radar.example.app", "Content-Type": "application/json"}, body=b"{}")
        self.assertEqual(status, 403)

    def test_security_headers_survive_the_adapter(self):
        _, headers, _ = call(self.app, "GET", "/login")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")


if __name__ == "__main__":
    unittest.main()
