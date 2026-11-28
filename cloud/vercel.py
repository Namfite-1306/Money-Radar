"""Adapter between the Vercel Python runtime (BaseHTTPRequestHandler) and cloud.handlers."""
from http.server import BaseHTTPRequestHandler
import os
from urllib.parse import urlsplit

from .handlers import App, Request

MAX_READ = 65536
_app = None


def application():
    global _app
    if _app is None:
        _app = App(os.environ)
    return _app


def make_handler(route):
    class handler(BaseHTTPRequestHandler):
        def run(self, method):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            body = self.rfile.read(min(max(length, 0), MAX_READ)) if length > 0 else b""
            query = urlsplit(self.path).query
            response = application().handle(Request(method, route, query, dict(self.headers), body))
            self.send_response(response.status)
            for name, value in response.all_headers():
                self.send_header(name, value)
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(response.body)

        def do_GET(self):
            self.run("GET")

        def do_POST(self):
            self.run("POST")

        def log_message(self, *args):
            pass

    return handler
