"""Verify an isolated source-only copy without .env, data or third-party site packages.

python portable_check.py --json data/portable-check.json
Only a temporary localhost server is launched; no collector or external service is used.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.request import urlopen
from zipfile import ZipFile

from radar import ROOT, console_utf8


def check(source_archive=None):
    with TemporaryDirectory(prefix="radar-clean-copy-") as directory:
        root = Path(directory)
        if source_archive:
            with ZipFile(source_archive) as archive:
                if len(archive.infolist()) > 5000 or sum(i.file_size for i in archive.infolist()) > 200_000_000:
                    raise ValueError("Archive exceeds source-package limits")
                for item in archive.infolist():
                    name = item.filename.replace("\\", "/"); path = Path(name)
                    if path.is_absolute() or PureWindowsPath(name).drive or ".." in path.parts or stat.S_ISLNK(item.external_attr >> 16):
                        raise ValueError("Unsafe archive entry")
                    if any(p.lower() in {".env", ".venv", ".git", "data"} for p in path.parts):
                        raise ValueError("Private path in source package")
                archive.extractall(root)
        else:
            for source in ROOT.glob("*.py"):
                if not source.is_symlink(): shutil.copy2(source, root/source.name)
            for name in ["README.md", "DEPLOY.md", "requirements.txt", ".env.example"]:
                shutil.copy2(ROOT/name, root/name)
            for name in ["web", "cloud", "api"]:
                shutil.copytree(ROOT/name, root/name, ignore=shutil.ignore_patterns("__pycache__", ".env", "*.sqlite3"))
            (root/"market-context.json").write_text('{"etf":[],"holdings":[]}', encoding="utf-8")
        assert not (root/".env").exists() and not (root/"data").exists()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SSI_", "TELEGRAM_", "SUPABASE_", "RADAR_")) and k != "PYTHONPATH"}
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0)); port = probe.getsockname()[1]
        child = subprocess.Popen([sys.executable, "-S", "app.py", "--port", str(port)], cwd=str(root), env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=flags)
        result = {"source_only": True, "site_packages_disabled": True, "credentials_removed": True,
                  "tested_archive": str(source_archive) if source_archive else None}
        try:
            deadline = monotonic()+15
            while True:
                try:
                    with urlopen("http://127.0.0.1:"+str(port)+"/", timeout=1) as response:
                        result["html_status"] = response.status
                    break
                except OSError:
                    if child.poll() is not None or monotonic() > deadline: raise RuntimeError("Clean-copy server failed to start") from None
                    sleep(.1)
            for path, name in [("/api/radar?source=demo", "dashboard"),
                               ("/api/market-evaluation?source=demo", "study"),
                               ("/api/readiness?mode=demo", "readiness")]:
                with urlopen("http://127.0.0.1:"+str(port)+path, timeout=20) as response: data = json.load(response)
                if name == "dashboard":
                    result["demo_rows"] = len(data["rows"])
                    result["demo_catalog"] = len(data["monitor"]["catalog"])
                if name == "study": result["demo_study_source"], result["demo_events"] = data["source"], data["events"]
                if name == "readiness": result["demo_configuration_ready"] = data["configuration_ready"]
            preflight = subprocess.run([sys.executable, "-S", "preflight.py", "--mode", "demo"], cwd=str(root), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, creationflags=flags)
            result["preflight_exit"] = preflight.returncode
        finally:
            child.terminate()
            try: child.wait(timeout=8)
            except subprocess.TimeoutExpired: child.kill(); child.wait(timeout=8)
            if child.stderr: child.stderr.close()
        source = root/"data"/"radar-ssi.sqlite3"; backup = root/"backup.sqlite3"
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(backup)) as dst:
            before = src.execute("SELECT count(*) FROM radar_events").fetchone()[0]; src.backup(dst)
            src.execute("DELETE FROM radar_events"); src.commit()
            dst.backup(src)
            result["backup_restore"] = src.execute("SELECT count(*) FROM radar_events").fetchone()[0] == before
            result["sqlite_integrity"] = src.execute("PRAGMA quick_check").fetchone()[0]
            result["real_events"] = src.execute("SELECT count(*) FROM market_events WHERE source='ssi'").fetchone()[0]
        result["passed"] = bool(result.get("demo_rows") and result.get("demo_catalog") and result.get("demo_events") and result.get("demo_configuration_ready")
            and result.get("preflight_exit") == 0 and result.get("backup_restore") and result["real_events"] == 0 and result["sqlite_integrity"] == "ok")
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument("--json")
    parser.add_argument("--archive", type=Path, help="Test this source ZIP instead of a clean copy.")
    args = parser.parse_args(); console_utf8(); result = check(args.archive)
    if args.json:
        out = Path(args.json); out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(not result["passed"])
