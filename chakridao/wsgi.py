"""One WSGI app for the whole site: the API (/api/<name>) and the web pages (public/).

Vercel runs it from api/index.py; dev_server.py runs the same app locally.
"""
from __future__ import annotations

import mimetypes
from pathlib import Path

from .web import MAX_BODY, handle_raw

PUBLIC = Path(__file__).resolve().parent.parent / "public"

SECURITY_HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Opener-Policy", "same-origin-allow-popups"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
    ("Content-Security-Policy",
     "default-src 'self'; script-src 'self' https://accounts.google.com/gsi/client; "
     "style-src 'self' 'unsafe-inline' https://accounts.google.com/gsi/style; frame-src https://accounts.google.com/gsi/; "
     "connect-src 'self' https://accounts.google.com/gsi/; img-src 'self' data: https://*.googleusercontent.com; "
     "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
]
STATUS = {200: "OK", 204: "No Content", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
          404: "Not Found", 405: "Method Not Allowed", 413: "Payload Too Large", 429: "Too Many Requests",
          500: "Internal Server Error", 503: "Service Unavailable"}


def _status(code: int) -> str:
    return f"{code} {STATUS.get(code, 'Status')}"


def _api(environ, start_response, route: str):
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    headers = {k[5:].replace("_", "-").lower(): v for k, v in environ.items() if k.startswith("HTTP_")}
    if environ.get("CONTENT_TYPE"):
        headers["content-type"] = environ["CONTENT_TYPE"]
    if length > MAX_BODY:
        body = b'{"error": "The upload is too large."}'
        start_response(_status(413), [("Content-Type", "application/json"), ("Content-Length", str(len(body))),
                                      ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")])
        return [body]
    raw = environ["wsgi.input"].read(length) if length > 0 else b""
    path = environ.get("PATH_INFO", "/") + ("?" + environ["QUERY_STRING"] if environ.get("QUERY_STRING") else "")
    resp = handle_raw(route, environ["REQUEST_METHOD"], path, headers, raw, environ.get("REMOTE_ADDR", ""))
    body = resp.encode()
    # resp.headers already carries the security headers added by middleware.harden()
    start_response(_status(resp.status), [("Content-Type", resp.content_type), ("Content-Length", str(len(body))),
                                          *resp.headers])
    return [body]


def _static(environ, start_response, path: str):
    if environ["REQUEST_METHOD"] not in ("GET", "HEAD"):
        start_response(_status(405), [("Content-Type", "text/plain"), *SECURITY_HEADERS])
        return [b"Method not allowed"]
    target = (PUBLIC / path.lstrip("/")).resolve()
    if not (target.is_file() and PUBLIC in target.parents):
        if "." in path.rsplit("/", 1)[-1]:  # a missing file (e.g. /favicon.ico): real 404, not the app page
            start_response(_status(404), [("Content-Type", "text/plain"), *SECURITY_HEADERS])
            return [b"Not found"]
        target = PUBLIC / "index.html"  # single-page app: /jobs, /cv … all load index.html
    data = target.read_bytes()
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
        ctype += "; charset=utf-8"
    cache = "no-store" if target.name == "index.html" else "public, max-age=300"
    start_response(_status(200), [("Content-Type", ctype), ("Content-Length", str(len(data))),
                                  ("Cache-Control", cache), *SECURITY_HEADERS])
    return [] if environ["REQUEST_METHOD"] == "HEAD" else [data]


def app(environ, start_response):
    path = environ.get("PATH_INFO") or "/"
    # vercel.json rewrites /api/<name> to /api/index?route=<name>; locally the path is used directly
    query = dict(p.split("=", 1) for p in (environ.get("QUERY_STRING") or "").split("&") if "=" in p)
    route = query.get("route") if path.rstrip("/") == "/api/index" else None
    if route is None and path.startswith("/api/"):
        route = path[5:].strip("/")
    if route is not None:
        return _api(environ, start_response, route)
    return _static(environ, start_response, path)
