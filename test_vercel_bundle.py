"""What Vercel would upload must serve the cloud handlers, not the local server.

A root ``app.py`` is picked up by Vercel as the entrypoint for every request, which silently replaces
``api/*.py`` and ``vercel.json`` rewrites (the deployed site then answered every URL with the local
server's "local access only" error). These tests rebuild the upload from ``.vercelignore`` and run it.
"""
from fnmatch import fnmatch
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parent
ENTRYPOINT_NAMES = {"app.py", "index.py", "server.py", "main.py", "wsgi.py", "asgi.py", "run.py", "application.py"}
ALLOWED_ENTRYPOINT = "index.py"   # the WSGI adapter around cloud.handlers


def ignore_patterns():
    lines = (ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines()
    return [line.strip().rstrip("/") for line in lines if line.strip() and not line.startswith("#")]


def uploaded(root=ROOT):
    patterns = ignore_patterns()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if not path.is_file() or any(part in {".git", "node_modules"} for part in relative.parts):
            continue
        if any(fnmatch(part, pattern) for part in relative.parts for pattern in patterns):
            continue
        yield relative


class VercelBundleTests(unittest.TestCase):
    def test_no_framework_entrypoint_is_uploaded(self):
        stray = [str(p) for p in uploaded() if len(p.parts) == 1 and p.name in ENTRYPOINT_NAMES - {ALLOWED_ENTRYPOINT}]
        self.assertEqual(stray, [], "Vercel would route every request to these instead of the cloud handlers")

    def test_the_only_entrypoint_is_the_cloud_adapter(self):
        source = (ROOT / ALLOWED_ENTRYPOINT).read_text(encoding="utf-8")
        self.assertIn("from cloud.wsgi import application", source)
        self.assertIn("app = application", source)
        self.assertFalse(re.search(r"^\s*(import app|from app import)", source, re.M))
        self.assertIn(ALLOWED_ENTRYPOINT, {p.as_posix() for p in uploaded()})

    def test_secrets_and_data_are_never_uploaded(self):
        names = {p.as_posix() for p in uploaded()}
        self.assertFalse([n for n in names if n == ".env" or n.startswith(("data/", ".venv/")) or ".sqlite3" in n])

    def test_cloud_code_never_imports_the_local_server(self):
        offenders = []
        for folder in ("cloud", "api"):
            for path in (ROOT / folder).rglob("*.py"):
                for line in path.read_text(encoding="utf-8").splitlines():
                    if line.strip() in {"import app", "from app import app"} or line.startswith("from app import"):
                        offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])

    def test_the_uploaded_files_alone_serve_every_cloud_route(self):
        with TemporaryDirectory() as directory:
            bundle = Path(directory)
            for relative in uploaded():
                target = bundle / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / relative, target)
            script = (
                "import glob, importlib.util, os, sys\n"
                "from http.server import BaseHTTPRequestHandler\n"
                "os.environ.update(RADAR_PASSWORD='a-long-test-password', RADAR_SESSION_SECRET='x'*40)\n"
                "for path in sorted(glob.glob('api/*.py')):\n"
                "    spec = importlib.util.spec_from_file_location('fn', path)\n"
                "    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)\n"
                "    assert issubclass(module.handler, BaseHTTPRequestHandler), path\n"
                "from cloud.handlers import App, Request\n"
                "app = App(os.environ)\n"
                "assert not os.path.exists('app.py'), 'local server must not be in the bundle'\n"
                "r = app.handle(Request('GET', 'web', 'f=index.html', {'Host': 'x.vercel.app'}))\n"
                "assert r.status == 302 and dict(r.headers)['Location'] == '/login', r.status\n"
                "r = app.handle(Request('GET', 'web', 'f=login.html', {'Host': 'x.vercel.app'}))\n"
                "assert r.status == 200 and b'login.js' in r.body, r.status\n"
                "r = app.handle(Request('GET', 'radar', '', {'Host': 'x.vercel.app'}))\n"
                "assert r.status == 401, r.status\n"
                "from analysis_tools import context_data, holdings_for\n"
                "holdings_for(context_data(), 'HPG')\n"
                "print('ok')\n")
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            result = subprocess.run([sys.executable, "-c", script], cwd=str(bundle), env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace")[-800:])
            self.assertIn(b"ok", result.stdout)

    def test_the_sample_session_ships_with_the_deployment(self):
        self.assertIn("cloud/demo_session.json.gz", {p.as_posix() for p in uploaded()})

    def test_every_api_function_file_is_present_in_the_bundle(self):
        names = {p.as_posix() for p in uploaded()}
        for route in ("radar", "evaluation", "holdings", "event-audit", "event-review", "login", "logout", "web"):
            self.assertIn("api/%s.py" % route, names)


if __name__ == "__main__":
    unittest.main()
