"""A built-in sample session, so the page is never empty (even before the collector has published).

``build_demo_payload.py`` regenerates ``demo_session.json.gz`` from the local simulator. It is clearly a
simulation (state "demo"); the web page labels it as such.
"""
import gzip
import json
from pathlib import Path

FILE = Path(__file__).resolve().parent / "demo_session.json.gz"


def demo_payload():
    """The bundled simulated session, or None when the file is missing or unreadable."""
    try:
        payload = json.loads(gzip.decompress(FILE.read_bytes()).decode("utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) and payload.get("rows") else None
