"""Dashboard payloads travel as gzip + base64 text: ~10x smaller, and a Vercel function response is capped at 4.5 MB."""
import base64
from hashlib import sha256
import gzip
import json


def pack(payload):
    """Return (base64 text, compressed size in bytes, digest of the uncompressed JSON)."""
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    compressed = gzip.compress(raw, 6, mtime=0)
    return base64.b64encode(compressed).decode("ascii"), len(compressed), sha256(raw).hexdigest()


def unpack(text):
    return json.loads(gzip.decompress(base64.b64decode(text)).decode("utf-8"))
