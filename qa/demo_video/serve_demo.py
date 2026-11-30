"""Dashboard on a COPY of the local database, for recording the demo video.

The copy means the demo can save a watchlist or a review without touching real data. Nothing here contacts
SSI or Telegram; the real .env is never served.
    RADAR_ROOT=<project> DEMO_PORT=8790 python qa/demo_video/serve_demo.py
"""
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

root = Path(os.environ.get("RADAR_ROOT") or Path(__file__).resolve().parents[2])
sys.path.insert(0, str(root))
os.chdir(root)
import app  # noqa: E402
from radar import database  # noqa: E402

folder = Path(tempfile.mkdtemp(prefix="radar-demo-db-"))
copy = folder / "radar-ssi.sqlite3"
if app.DB.is_file():
    with sqlite3.connect(app.DB.resolve().as_uri() + "?mode=ro", uri=True) as source, sqlite3.connect(copy) as target:
        source.backup(target)
app.DB = copy
app.database = lambda: database(copy)

# The built-in simulation source has only a 4-symbol, one-slot fixture. For the recording, the dashboard's demo
# source uses the full synthetic trading day (12 symbols, 36 sessions) so replay, heat map and basket filters work.
# The evaluation and dossier endpoints keep the original fixture, which carries the precomputed outcomes.
from contextlib import ExitStack  # noqa: E402
import build_demo_payload as rich  # noqa: E402
synthetic = folder / "synthetic-market.sqlite3"
simulated_day = rich.prepare(synthetic)
original_dashboard = app.dashboard


def dashboard(source, *args, **kwargs):
    if source != "demo":
        return original_dashboard(source, *args, **kwargs)
    with ExitStack() as stack:
        for item in rich.lab_patches(synthetic, simulated_day):
            stack.enter_context(item)
        return original_dashboard(source, *args, **kwargs)


app.dashboard = dashboard
sys.argv = ["app.py", "--port", os.environ.get("DEMO_PORT", "8790")]
print("demo dashboard on a copy of the database", flush=True)
app.main()
