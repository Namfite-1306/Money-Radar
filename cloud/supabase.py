"""Minimal Supabase (PostgREST) client on the standard library: no extra dependencies on Vercel."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

BATCH = 200


class SupabaseError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class NotConfigured(SupabaseError):
    """SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY missing or malformed: a deployment problem, not a bad request."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def valid_url(url):
    parts = urlsplit(url)
    local = parts.hostname in {"localhost", "127.0.0.1"}
    return bool(parts.hostname) and (parts.scheme == "https" or (local and parts.scheme == "http")) \
        and not parts.path.strip("/") and not parts.query


class Supabase:
    def __init__(self, url, key, timeout=20, opener=None):
        url = (url or "").strip().rstrip("/")
        if not valid_url(url):
            raise ValueError("SUPABASE_URL phải là địa chỉ HTTPS dạng https://<project>.supabase.co.")
        if len(key or "") < 20:
            raise ValueError("Thiếu SUPABASE_SERVICE_ROLE_KEY.")
        self.url, self.key, self.timeout = url, key.strip(), timeout
        self.opener = opener or build_opener(_NoRedirect())

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(env.get("SUPABASE_URL", ""), env.get("SUPABASE_SERVICE_ROLE_KEY", ""))

    def request(self, method, path, params=None, body=None, prefer=None):
        url = self.url + "/rest/v1/" + path
        if params:
            url += "?" + urlencode(params)
        headers = {"apikey": self.key, "Authorization": "Bearer " + self.key,
                   "Content-Type": "application/json", "Accept": "application/json"}
        if prefer:
            headers["Prefer"] = prefer
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8") if body is not None else None
        try:
            with self.opener.open(Request(url, data=data, headers=headers, method=method), timeout=self.timeout) as response:
                text = response.read().decode("utf-8")
        except HTTPError as error:
            detail = ""
            try:
                detail = json.loads(error.read().decode("utf-8")).get("message", "")
            except (ValueError, AttributeError, OSError):
                pass
            raise SupabaseError(error.code, detail or "Supabase từ chối yêu cầu.") from None
        except (URLError, TimeoutError, OSError) as error:
            raise SupabaseError(503, "Không kết nối được Supabase (%s)." % type(error).__name__) from None
        return json.loads(text) if text else None

    def select(self, table, **params):
        return self.request("GET", table, params) or []

    def upsert(self, table, rows, on_conflict, ignore_duplicates=False):
        rows = list(rows)
        resolution = "ignore-duplicates" if ignore_duplicates else "merge-duplicates"
        for start in range(0, len(rows), BATCH):
            self.request("POST", table, {"on_conflict": on_conflict}, rows[start:start + BATCH],
                         prefer="resolution=%s,return=minimal" % resolution)

    def delete(self, table, **filters):
        if not filters:
            raise ValueError("Refusing to delete without a filter.")
        self.request("DELETE", table, filters, prefer="return=minimal")

    def rpc(self, name, payload):
        return self.request("POST", "rpc/" + name, body=payload)
