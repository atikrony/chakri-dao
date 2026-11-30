"""Owner-only admin area: the table of all users and their CVs.

Access rules (all enforced here on the server, on every request; the browser only hides the link):
  - The session's email must be in ADMIN_EMAILS AND must come from a verified Google sign-in
    (the dev sign-in only counts on a local dev server, where it is the only sign-in there is).
  - The session must be fresh (signed in within ADMIN_MAX_SESSION_AGE), so a stolen or
    forgotten long-lived cookie is not enough to open everybody's data.
  - Everyone else gets a plain 404: the admin area does not reveal that it exists.
  - Per-admin rate limit, and every view/download is written to an encrypted audit log.
  - The admin can read accounts, CVs and preferences, but never a user's own JSearch API key.

  GET /api/admin-users                    table of every user (+ recent audit log)
  GET /api/admin-user?uid=<id>            one user's account, CV versions, preferences, last search
  GET /api/admin-cvfile?uid=<id>&v=<n>    download one of a user's CV versions (current if v is omitted)
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from . import security, web
from .store import get_store

ADMIN_EMAILS = frozenset({"atiqrony.aiub@gmail.com"})
ADMIN_MAX_SESSION_AGE = timedelta(hours=12)
USER_INDEX = "users:index"                 # Redis set of every user id (ids are HMACs, not personal data)
USER_INDEX_BACKFILLED = "users:index:v1"   # marker: accounts created before the index existed were added
AUDIT_KEY = "admin:audit"
AUDIT_MAX = 1000
_UID = re.compile(r"[0-9a-f]{32}")


# ------------------------------------------------------------------ who is an admin
def is_admin(sess: dict | None) -> bool:
    if not sess:
        return False
    email = str(sess.get("email", "")).strip().lower()
    if email not in ADMIN_EMAILS:
        return False
    provider = sess.get("provider")
    return provider == "google" or (provider == "dev" and web._dev_login_allowed())


def _require_admin(req) -> dict:
    sess = req.user
    if not is_admin(sess):
        raise web.ApiError(404, "Not found.")
    created = web._when(sess.get("created", ""))
    if datetime.now(timezone.utc) - created > ADMIN_MAX_SESSION_AGE:
        raise web.ApiError(403, "For your security, please log out and sign in again to open the admin area.")
    web.limit("admin", sess["uid"], 600, 3600)
    return sess


def _audit(sess: dict, action: str, target: str = "") -> None:
    raw = get_store().get(AUDIT_KEY)
    entries = security.decrypt_json(raw) if raw else []
    entries.append({"at": web.now_iso(), "by": sess.get("email", ""), "action": action, "target": target})
    get_store().set(AUDIT_KEY, security.encrypt_json(entries[-AUDIT_MAX:]))


def _uid_param(req) -> str:
    uid = str(req.query.get("uid", ""))
    if not _UID.fullmatch(uid):
        raise web.ApiError(400, "Invalid user id.")
    return uid


# ------------------------------------------------------------------ user index
def index_user(uid: str) -> None:
    get_store().sadd(USER_INDEX, uid)


def unindex_user(uid: str) -> None:
    get_store().srem(USER_INDEX, uid)


def _all_uids() -> list[str]:
    store = get_store()
    if not store.get(USER_INDEX_BACKFILLED):
        found = [k.split(":")[1] for k in store.scan_keys("u:*:account")]
        found = [u for u in found if _UID.fullmatch(u)]
        if found:
            store.sadd(USER_INDEX, *found)
        store.set(USER_INDEX_BACKFILLED, "1")
    return [u for u in store.smembers(USER_INDEX) if _UID.fullmatch(u)]


def _decrypt(raw, default=None):
    return security.decrypt_json(raw) if raw else default


# ------------------------------------------------------------------ endpoints
def get_users(req) -> web.Response:
    sess = _require_admin(req)
    uids = _all_uids()
    parts = ("account", "cv", "cvversions", "results")
    rows = []
    for i in range(0, len(uids), 100):  # 400 keys per database round trip
        chunk = uids[i:i + 100]
        vals = get_store().mget(*[web._key(u, p) for u in chunk for p in parts])
        for j, uid in enumerate(chunk):
            acc, cv, versions, res = (_decrypt(v) for v in vals[j * 4:(j + 1) * 4])
            if not acc:
                continue  # account deleted
            rows.append({
                "uid": uid, "email": acc.get("email", ""), "name": acc.get("name", ""),
                "created_at": acc.get("created_at", ""), "last_login": acc.get("last_login", ""),
                "cv": {k: cv.get(k) for k in ("filename", "size", "uploaded_at", "version")} if cv else None,
                "versions": len(versions or []),
                "last_search": {"ran_at": res.get("ran_at", ""), "matches": res.get("total_matches", 0)} if res else None,
            })
    rows.sort(key=lambda r: r["last_login"], reverse=True)
    _audit(sess, "list users")
    raw = get_store().get(AUDIT_KEY)
    audit = list(reversed((_decrypt(raw, []))[-50:]))
    return web.Response(payload={"users": rows, "audit": audit})


def get_user(req) -> web.Response:
    sess = _require_admin(req)
    uid = _uid_param(req)
    acc = web.load(uid, "account")
    if not acc:
        raise web.ApiError(404, "User not found.")
    versions = web._versions(uid)
    current = (web._current_cv(uid) or {}).get("version")
    prefs = web._public_prefs(web._prefs(uid))  # never includes the user's own API key
    res = web.load(uid, "results")
    _audit(sess, "view user", acc.get("email", uid))
    return web.Response(payload={
        "uid": uid,
        "account": {k: acc.get(k, "") for k in ("email", "name", "picture", "created_at", "last_login")},
        "versions": [{"version": v["version"], "filename": v["filename"], "size": v["size"],
                      "uploaded_at": v["uploaded_at"], "current": v["version"] == current}
                     for v in reversed(versions)],
        "prefs": prefs,
        "last_search": {"ran_at": res.get("ran_at", ""), "matches": res.get("total_matches", 0),
                        "titles": res.get("titles_searched", [])} if res else None,
    })


def get_cvfile(req) -> web.Response:
    sess = _require_admin(req)
    uid = _uid_param(req)
    want = req.query.get("v")
    if want:
        try:
            meta = next((x for x in web._versions(uid) if x["version"] == int(want)), None)
        except ValueError:
            meta = None
    else:
        meta = web._current_cv(uid)
    data = web._version_bytes(uid, meta["version"]) if meta else None
    if data is None:
        raise web.ApiError(404, "No CV found.")
    acc = web.load(uid, "account") or {}
    _audit(sess, f"download CV v{meta['version']}", acc.get("email", uid))
    safe_name = re.sub(r'[^\w.\- ]', "_", meta["filename"]) or "cv" + meta["ext"]
    return web.Response(body=data, content_type=web.CV_TYPES.get(meta["ext"], "application/octet-stream"),
                        headers=[("Content-Disposition", f'attachment; filename="{safe_name}"')])


ADMIN_ROUTES = {
    ("admin-users", "GET"): get_users,
    ("admin-user", "GET"): get_user,
    ("admin-cvfile", "GET"): get_cvfile,
}
