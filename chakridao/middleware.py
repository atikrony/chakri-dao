"""Security middleware: every API request passes through these checks before any handler runs.

Order:
  1. request id + timing (for logs that contain no personal data)
  2. method allow-list (no CORS: OPTIONS and unknown methods are refused)
  3. host allow-list (optional, ALLOWED_HOSTS env var)
  4. global per-IP rate limit (shared by all server instances via the store)
  5. CSRF protection for anything that changes data: custom header, Origin and
     Sec-Fetch-Site checks, JSON-only bodies
  6. authentication guard: every route except a short public list needs a valid session;
     the user is attached to the request as req.user
  7. response hardening: security headers, no caching of API answers
"""
from __future__ import annotations

import hashlib
import os
import time
import uuid
from urllib.parse import urlparse

from . import security
from .store import StoreError, get_store

# cron has no session: it checks its own secret (CRON_SECRET) inside the handler
PUBLIC_ROUTES = {("config", "GET"), ("auth", "POST"), ("me", "GET"), ("cron", "GET")}
ALLOWED_METHODS = {"GET", "POST", "PUT", "DELETE"}
STATE_CHANGING = {"POST", "PUT", "DELETE"}
SESSION_TTL = 7 * 24 * 3600
IP_LIMIT, IP_WINDOW = 3000, 600         # per IP per 10 min, all API routes (high: mobile carriers share IPs)

API_HEADERS = [
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
]


class Blocked(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------ cookies
def parse_cookies(header: str) -> dict:
    """Tolerant cookie parser. Python's SimpleCookie silently gives up on cookies such as Google's
    g_state={"i_l":0}, which made the session cookie invisible right after Google sign-in."""
    out = {}
    for part in (header or "").split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name and name not in out:
            out[name] = value.strip().strip('"')
    return out


def is_secure(req) -> bool:
    return bool(os.environ.get("VERCEL")) or req.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


def cookie_name(req) -> str:
    return "__Host-cd_session" if is_secure(req) else "cd_session"


def session_cookie(req, value: str, max_age: int) -> tuple[str, str]:
    c = f"{cookie_name(req)}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
    return ("Set-Cookie", c + ("; Secure" if is_secure(req) else ""))


def session_token(req) -> str:
    return parse_cookies(req.headers.get("cookie", "")).get(cookie_name(req), "")


def load_session(req) -> dict | None:
    """Return the signed-in session, or None. Rejects forged tokens without a database lookup."""
    token = session_token(req)
    if not token or len(token) > 200:
        return None
    issued = security.check_token(token)
    if issued is None:
        return None
    key = "sess:" + security.token_hash(token)
    raw = get_store().get(key)
    # a brand-new session may not have reached a read replica yet: retry briefly
    tries = 0
    while raw is None and time.time() - issued < 20 and tries < 4:
        time.sleep(0.25)
        raw = get_store().get(key)
        tries += 1
    if not raw:
        return None
    return security.decrypt_json(raw)


# ------------------------------------------------------------------ checks
def _ip_hash(ip: str) -> str:
    return hashlib.sha256(("ip:" + ip).encode()).hexdigest()[:16]


def _check_host(req) -> None:
    allowed = [h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
    if not allowed:
        return
    host = req.headers.get("host", "").split(":")[0].lower()
    if not any(host == a or (a.startswith(".") and host.endswith(a)) for a in allowed):
        raise Blocked(400, "Invalid host.")


def _check_csrf(req) -> None:
    if req.method not in STATE_CHANGING:
        return
    if req.headers.get("x-cd") != "1":
        raise Blocked(403, "Invalid request.")
    origin = req.headers.get("origin")
    if origin and urlparse(origin).netloc != req.headers.get("host", ""):
        raise Blocked(403, "Invalid request.")
    site = req.headers.get("sec-fetch-site")
    if site and site not in ("same-origin", "none"):
        raise Blocked(403, "Invalid request.")
    if req.body:
        ctype = req.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise Blocked(415, "Requests must be sent as JSON.")


def _check_rate(req) -> None:
    slot = int(time.time() // IP_WINDOW)
    try:
        count = get_store().incr(f"rl:ip:{_ip_hash(req.ip or '?')}:{slot}", IP_WINDOW + 5)
    except StoreError:
        return  # database briefly unreachable: don't take public pages down with it (data routes still need it)
    if count > IP_LIMIT:
        raise Blocked(429, "Too many requests – please wait a few minutes and try again.")


def run(route: str, req, handler, route_exists: bool):
    """Run the middleware chain, then the handler. Returns the handler's Response (or raises Blocked)."""
    if req.method not in ALLOWED_METHODS:
        raise Blocked(405, "Method not allowed.")
    _check_host(req)
    if not route_exists:
        raise Blocked(404, "Not found.")
    if handler is None:
        raise Blocked(405, "Method not allowed.")
    _check_rate(req)
    _check_csrf(req)
    req.user = None
    if (route, req.method) not in PUBLIC_ROUTES:
        sess = load_session(req)
        if not sess:
            raise Blocked(401, "Please sign in.")
        req.user = sess
    return handler(req)


def harden(resp, req, request_id: str, started: float, route: str) -> None:
    """Add security headers and write one log line (no emails, no raw IPs, no tokens)."""
    have = {k.lower() for k, _ in resp.headers}
    for k, v in API_HEADERS:
        if k.lower() not in have:
            resp.headers.append((k, v))
    if is_secure(req):
        resp.headers.append(("Strict-Transport-Security", "max-age=31536000; includeSubDomains"))
    resp.headers.append(("X-Request-ID", request_id))
    ms = int((time.time() - started) * 1000)
    print(f"api id={request_id} {req.method} /{route} -> {resp.status} {ms}ms ip={_ip_hash(req.ip or '?')}")


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]
