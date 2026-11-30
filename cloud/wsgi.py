"""WSGI entrypoint for Vercel's Python "backend framework" mode.

Vercel auto-detects a root ``app``/``index``/... entrypoint and, when it finds one, sends EVERY request
to it instead of to ``api/*.py``. The same handlers therefore also answer by URL path here, so the
deployment works whichever mode Vercel picks: ``/api/<route>``, ``/``, ``/login`` and the page assets.
"""
from http import HTTPStatus
import os
from urllib.parse import parse_qs

from .handlers import PRIVATE_FILES, PUBLIC_FILES, App, Request, fail

MAX_READ = 65536
PAGES = {"/": "index.html", "/login": "login.html"}
_app = None


def application_state():
    global _app
    if _app is None:
        _app = App(os.environ)
    return _app


def resolve(path, query):
    """Map a URL to (route, query string) for the shared handlers; None when it is not ours."""
    path = "/" + path.strip("/") if path.strip("/") else "/"
    if path.startswith("/api/"):
        route = path[5:].strip("/")
        return (route, query) if route and "/" not in route else None
    name = PAGES.get(path) or path.lstrip("/")
    if name in PUBLIC_FILES or name in PRIVATE_FILES:
        return "web", "f=" + name
    return None


def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    target = resolve(environ.get("PATH_INFO", "/"), environ.get("QUERY_STRING", ""))
    if target is None:
        response = fail(404, "Không tìm thấy chức năng.")
    else:
        # An explicit ?f= on /api/web wins; for pretty URLs resolve() already set it.
        route, query = target
        if route == "web" and "f" not in parse_qs(query):
            query = "f=index.html"
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        body = environ["wsgi.input"].read(min(max(length, 0), MAX_READ)) if length > 0 else b""
        headers = {key[5:].replace("_", "-"): value for key, value in environ.items() if key.startswith("HTTP_")}
        if environ.get("CONTENT_TYPE"):
            headers["Content-Type"] = environ["CONTENT_TYPE"]
        response = application_state().handle(Request(method, route, query, headers, body))
    status = "%d %s" % (response.status, HTTPStatus(response.status).phrase)
    start_response(status, response.all_headers())
    return [response.body]
