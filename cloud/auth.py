"""Single-owner password login with a stateless signed cookie (no database needed on Vercel).

Cookie = ``expiry.nonce.signature``; the signature is HMAC-SHA256 over ``expiry.nonce`` with
RADAR_SESSION_SECRET. The CSRF token for writes is derived from the signature, so it is bound to
the session and needs no storage either.
"""
import hashlib
import hmac
import secrets
import time

COOKIE = "radar_session"
TTL = 12 * 3600
MIN_PASSWORD = 12
MIN_SECRET = 32


class Settings:
    def __init__(self, env):
        self.password = (env.get("RADAR_PASSWORD") or "").strip()
        self.secret = (env.get("RADAR_SESSION_SECRET") or "").strip()

    @property
    def public(self):
        """No login configured at all: the deployment is an open, read-only view."""
        return not self.password and not self.secret

    @property
    def configured(self):
        return len(self.password) >= MIN_PASSWORD and len(self.secret) >= MIN_SECRET


def _sign(secret, message):
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def check_password(settings, supplied):
    if not settings.configured or not isinstance(supplied, str):
        return False
    # Compare digests so length differences do not leak through timing.
    left = hashlib.sha256(supplied.encode()).digest()
    right = hashlib.sha256(settings.password.encode()).digest()
    return hmac.compare_digest(left, right)


def issue(settings, now=None):
    expiry = int((time.time() if now is None else now) + TTL)
    body = "%d.%s" % (expiry, secrets.token_hex(8))
    return body + "." + _sign(settings.secret, body)


def cookie_value(header):
    for part in (header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE:
            return value
    return None


def verify(settings, cookie, now=None):
    """Return the signature when the cookie is genuine and unexpired, else None."""
    if not settings.configured or not cookie:
        return None
    parts = cookie.split(".")
    if len(parts) != 3 or not parts[0].isdigit():
        return None
    body = ".".join(parts[:2])
    if not hmac.compare_digest(_sign(settings.secret, body), parts[2]):
        return None
    if int(parts[0]) < (time.time() if now is None else now):
        return None
    return parts[2]


def csrf_token(settings, signature):
    return _sign(settings.secret, "csrf|" + signature)[:43]


def csrf_ok(settings, signature, supplied):
    return bool(signature) and isinstance(supplied, str) and hmac.compare_digest(
        csrf_token(settings, signature).encode(), supplied.encode())


def set_cookie(value, max_age=TTL):
    return "%s=%s; Max-Age=%d; Path=/; HttpOnly; Secure; SameSite=Strict" % (COOKIE, value, max_age)
