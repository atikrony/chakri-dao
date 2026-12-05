"""HTTP API for the Chakri Dao web app (api/index.py and dev_server.py both run this through wsgi.py).

Security checks (sign-in, CSRF, rate limits, headers) live in middleware.py and run before every
handler. The signed-in user is taken ONLY from the session (req.user) – never from the request
body – so one user can never read or change another user's data. All user data is encrypted.

  GET    /api/config     Google client id for the sign-in button               (public)
  POST   /api/auth       {action: "login", credential} | {action: "logout"}     (public)
  GET    /api/me         who is signed in                                       (public)
  GET    /api/cv         current CV, titles/skills read from it, all saved versions
  POST   /api/cv         upload a new CV {filename, data: base64}  |  {action: "restore", version}
  DELETE /api/cv         stop using the current CV (every version stays in the backup)
  GET    /api/cvfile     download the current CV, or ?v=<n> for a saved version
  GET    /api/prefs      preferences            PUT /api/prefs   change preferences
  GET    /api/jobs       your last job list     POST /api/jobs   run a new search (reads the latest CV)
  POST   /api/check      {ids: [...]} confirm those jobs' posts are still live
  GET    /api/applied    jobs the user marked as applied
  POST   /api/applied    {action: "add", id} | {action: "remove", key}
  GET    /api/removed    jobs the user removed from their list (never shown again)
  POST   /api/removed    {action: "add", id} | {action: "remove", key}   ("remove" = restore the job)
  DELETE /api/account    delete your account and all your data (including CV backups)
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from . import middleware, security, vocab
from .cv_reader import build_profile_from_text, read_bytes
from .liveness import check_live
from .models import Job
from .pipeline import collect, dedupe, filter_jobs, sort_jobs
from .store import StoreError, get_store
from .util import norm, parse_dt, safe_url

MAX_CV_BYTES = 3 * 1024 * 1024          # Vercel accepts request bodies up to 4.5 MB (base64 adds 33 %)
MAX_BODY = 4_400_000
MAX_CV_VERSIONS = 100
SEARCHED_TITLES = 7
MAX_RESULTS = 150
MAX_DESC = 8000
COLLECT_TIMEOUT = float(os.environ.get("COLLECT_TIMEOUT", "35"))
CHECK_BUDGET = float(os.environ.get("CHECK_BUDGET", "40"))
MAX_CHECK_BATCH = 30
CV_TYPES = {".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}

# Pages we open for the live check (the job boards our sources link to).
CHECK_HOSTS = ("himalayas.app", "remotive.com", "remoteok.com", "remoteok.io", "jobicy.com",
               "weworkremotely.com", "workingnomads.com", "reliefweb.int")

DEFAULT_PREFS = {
    "extra_titles": [], "exclude_titles": [], "extra_skills": [], "exclude_skills": [],
    "max_age_days": 30, "min_score": 40, "exclude_title_words": [],
    "remote_anywhere": True, "include_unclear_region": True, "check_live": True,
    "region": vocab.DEFAULT_REGION, "jsearch_key": "", "updated_at": "",
}
REGION_CHOICES = sorted(({"code": c, "name": r["name"]} for c, r in vocab.REGIONS.items()), key=lambda r: r["name"])


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _when(s: str) -> datetime:
    """Parse a stored timestamp (old ones have seconds, new ones milliseconds)."""
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ request / response
class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass
class Request:
    method: str
    path: str
    headers: dict          # lower-case names
    body: bytes = b""
    ip: str = ""
    user: dict | None = None

    @property
    def query(self) -> dict:
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def json(self) -> dict:
        try:
            body = json.loads(self.body or b"{}")
        except ValueError:
            raise ApiError(400, "Invalid request.")
        if not isinstance(body, dict):
            raise ApiError(400, "Invalid request.")
        return body


@dataclass
class Response:
    status: int = 200
    payload: object = None
    body: bytes | None = None
    content_type: str = "application/json; charset=utf-8"
    headers: list = field(default_factory=list)

    def encode(self) -> bytes:
        if self.body is not None:
            return self.body
        return json.dumps(self.payload if self.payload is not None else {}, ensure_ascii=False).encode("utf-8")


# ------------------------------------------------------------------ storage helpers (per user)
def _key(uid: str, part: str) -> str:
    return f"u:{uid}:{part}"


def load(uid: str, part: str, default=None):
    raw = get_store().get(_key(uid, part))
    return security.decrypt_json(raw) if raw else default


def save(uid: str, part: str, obj) -> None:
    get_store().set(_key(uid, part), security.encrypt_json(obj))


def limit(bucket: str, ident: str, n: int, window: int) -> None:
    """Per-user rate limit shared by all server instances (counts live in the store)."""
    slot = int(time.time() // window)
    if get_store().incr(f"rl:{bucket}:{ident}:{slot}", window + 5) > n:
        raise ApiError(429, "Too many requests – please wait a little and try again.")


def uid_of(req: Request) -> str:
    return req.user["uid"]


# ------------------------------------------------------------------ CV backup ("table" of versions)
# u:<uid>:cvversions  -> encrypted list of {version, filename, ext, size, sha256, uploaded_at}
# u:<uid>:cvv:<n>     -> encrypted file bytes of version n (kept forever, until the account is deleted)
# u:<uid>:cv          -> the version in use now: {version, filename, ext, size, uploaded_at}
def _versions(uid: str) -> list[dict]:
    _migrate_old_cv(uid)
    return load(uid, "cvversions", [])


def _migrate_old_cv(uid: str) -> None:
    """Accounts created before versioning stored one file under u:<uid>:cvdata – move it into the backup."""
    meta = load(uid, "cv")
    if not meta or "version" in meta:
        return
    raw = get_store().get(_key(uid, "cvdata"))
    if not raw:
        return
    data = security.decrypt_bytes(raw)
    versions = load(uid, "cvversions", [])
    v = max((x["version"] for x in versions), default=0) + 1
    get_store().set(_key(uid, f"cvv:{v}"), raw)
    versions.append({"version": v, "filename": meta["filename"], "ext": meta["ext"], "size": len(data),
                     "sha256": hashlib.sha256(data).hexdigest(), "uploaded_at": meta["uploaded_at"]})
    save(uid, "cvversions", versions)
    save(uid, "cv", {**meta, "version": v})
    get_store().delete(_key(uid, "cvdata"))


def _current_cv(uid: str) -> dict | None:
    _migrate_old_cv(uid)
    return load(uid, "cv")


def _version_bytes(uid: str, version: int) -> bytes | None:
    raw = get_store().get(_key(uid, f"cvv:{int(version)}"))
    return security.decrypt_bytes(raw) if raw else None


# ------------------------------------------------------------------ input helpers
def _str_list(value, max_items: int, max_len: int) -> list[str]:
    if not isinstance(value, list):
        return []
    out, seen = [], set()
    for v in value:
        if not isinstance(v, str):
            continue
        v = re.sub(r"\s+", " ", v).strip()[:max_len]
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
        if len(out) >= max_items:
            break
    return out


def _num(value, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _prefs(uid: str) -> dict:
    return {**DEFAULT_PREFS, **load(uid, "prefs", {})}


def _cfg(p: dict) -> dict:
    return {
        "search": {
            "extra_titles": p["extra_titles"], "exclude_titles": p["exclude_titles"],
            "extra_keywords": p["extra_skills"], "exclude_title_words": p["exclude_title_words"],
            "min_score": p["min_score"], "max_titles": SEARCHED_TITLES,
        },
        "freshness": {"max_age_days": p["max_age_days"]},
        "location": {"remote_anywhere": p["remote_anywhere"], "include_unclear_region": p["include_unclear_region"],
                     "region": vocab.region(p["region"])["code"]},
        "sources": {},
        "jsearch": {"monthly_limit": 10**9, "max_requests_per_run": 8},
    }


def _profile(uid: str, p: dict):
    """Read the user's CURRENT CV and apply their own title/skill edits."""
    meta = _current_cv(uid)
    data = _version_bytes(uid, meta["version"]) if meta else None
    if not meta or data is None:
        return None, None
    text = read_bytes(data, meta["ext"])
    prof = build_profile_from_text(text, _cfg(p), meta["filename"])
    gone = {norm(s) for s in p["exclude_skills"]}
    prof.skills = [s for s in prof.skills if norm(s) not in gone][:80]
    return meta, prof


def _cv_view(uid: str) -> dict:
    versions = _versions(uid)
    p = _prefs(uid)
    meta, prof = _profile(uid, p)
    current = meta["version"] if meta else None
    out = {
        "cv": None,
        "versions": [{"version": v["version"], "filename": v["filename"], "size": v["size"],
                      "uploaded_at": v["uploaded_at"], "current": v["version"] == current}
                     for v in reversed(versions)],
    }
    if not meta:
        return out
    warning = ""
    if prof.word_count < 30:
        warning = ("Very little text could be read from this file. If it is a scanned image, upload a "
                   "text PDF or DOCX, or add job titles and skills by hand.")
    elif not prof.match_titles:
        warning = "No job titles were recognised. Add the job titles you want below."
    out.update({
        "cv": {k: meta[k] for k in ("filename", "size", "uploaded_at", "version")},
        "profile": {"titles": prof.match_titles, "skills": prof.skills, "searched_count": SEARCHED_TITLES,
                    "word_count": prof.word_count, "warning": warning},
        "edits": {k: p[k] for k in ("extra_titles", "exclude_titles", "extra_skills", "exclude_skills")},
    })
    return out


def _job_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _checkable(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in CHECK_HOSTS)


def public_user(sess: dict) -> dict:
    return {"email": sess.get("email", ""), "name": sess.get("name", ""), "picture": safe_url(sess.get("picture"))}


# ------------------------------------------------------------------ endpoints: auth
def _dev_login_allowed() -> bool:
    return os.environ.get("DEV_LOGIN") == "1" and not os.environ.get("VERCEL")


def get_config(req: Request) -> Response:
    return Response(payload={"google_client_id": os.environ.get("GOOGLE_CLIENT_ID", ""),
                             "dev_login": _dev_login_allowed()})


def _verify_google(credential: str) -> dict:
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "")
    if not client_id:
        raise ApiError(500, "Google sign-in is not set up on this server yet.")
    from google.auth.transport import requests as grequests
    from google.oauth2 import id_token
    try:
        info = id_token.verify_oauth2_token(credential, grequests.Request(), client_id, clock_skew_in_seconds=10)
    except ValueError:
        raise ApiError(401, "Google sign-in could not be verified. Please try again.")
    if info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        raise ApiError(401, "Google sign-in could not be verified.")
    if not info.get("email_verified"):
        raise ApiError(403, "Please use a Google account with a verified email address.")
    return info


def post_auth(req: Request) -> Response:
    body = req.json()
    action = body.get("action")
    if action == "logout":
        token = middleware.session_token(req)
        if token:
            sess = middleware.load_session(req)
            get_store().delete("sess:" + security.token_hash(token))
            if sess:
                get_store().srem(_key(sess["uid"], "sessions"), security.token_hash(token))
        return Response(payload={"ok": True}, headers=[middleware.session_cookie(req, "", 0)])
    if action not in ("login", "dev"):
        raise ApiError(400, "Invalid request.")
    limit("login", hashlib.sha256((req.ip or "?").encode()).hexdigest()[:16], 120, 600)  # shared mobile IPs
    if action == "dev":
        if not _dev_login_allowed():
            raise ApiError(403, "Not available.")
        email = str(body.get("email") or "").strip().lower()[:120]
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ApiError(400, "Enter an email address.")
        info = {"sub": "dev:" + email, "email": email, "name": email.split("@")[0], "picture": ""}
        provider = "dev"
    else:
        provider = "google"
        credential = str(body.get("credential") or "")
        if not credential or len(credential) > 5000:
            raise ApiError(400, "Invalid request.")
        info = _verify_google(credential)

    # end any session this browser already had, so an old cookie can't linger
    old = middleware.session_token(req)
    if old:
        get_store().delete("sess:" + security.token_hash(old))
    uid = security.user_id(info["sub"])
    account = load(uid, "account", {}) or {"created_at": now_iso()}
    account.update({"email": info.get("email", ""), "name": info.get("name", ""),
                    "picture": info.get("picture", ""), "last_login": now_iso()})
    save(uid, "account", account)
    admin.index_user(uid)
    token = security.new_token()
    sess = {"uid": uid, "email": account["email"], "name": account["name"], "picture": account["picture"],
            "created": now_iso(), "provider": provider}
    thash = security.token_hash(token)
    get_store().set("sess:" + thash, security.encrypt_json(sess), middleware.SESSION_TTL)
    # remember this user's sessions so deleting the account can end them on every device
    get_store().sadd(_key(uid, "sessions"), thash)
    get_store().expire(_key(uid, "sessions"), middleware.SESSION_TTL + 60)
    return Response(payload={"user": public_user(sess), "has_cv": bool(_current_cv(uid)),
                             "is_admin": admin.is_admin(sess)},
                    headers=[middleware.session_cookie(req, token, middleware.SESSION_TTL)])


def get_me(req: Request) -> Response:
    sess = middleware.load_session(req)
    if not sess:
        return Response(payload={"user": None})  # not signed in (a normal answer, not an error)
    meta = _current_cv(sess["uid"])
    return Response(payload={"user": public_user(sess), "has_cv": bool(meta), "is_admin": admin.is_admin(sess),
                             "cv": {k: meta[k] for k in ("filename", "uploaded_at")} if meta else None})


# ------------------------------------------------------------------ endpoints: CV
def get_cv(req: Request) -> Response:
    return Response(payload=_cv_view(uid_of(req)))


def post_cv(req: Request) -> Response:
    uid = uid_of(req)
    body = req.json()
    if body.get("action") == "restore":
        return _restore_cv(uid, body.get("version"))
    limit("upload", uid, 30, 3600)
    name = os.path.basename(str(body.get("filename") or "cv.txt"))[:150] or "cv.txt"
    ext = os.path.splitext(name)[1].lower()
    if ext not in CV_TYPES:
        raise ApiError(400, "Please upload a PDF, DOCX or TXT file.")
    try:
        data = base64.b64decode(str(body.get("data") or ""), validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, "The file could not be read – please upload it again.")
    if not data:
        raise ApiError(400, "The file is empty.")
    if len(data) > MAX_CV_BYTES:
        raise ApiError(413, "The CV is larger than 3 MB. Please upload a smaller file.")
    try:
        read_bytes(data, ext)
    except Exception:
        raise ApiError(400, "This file could not be read. Try saving your CV as a text PDF or DOCX.")

    versions = _versions(uid)
    sha = hashlib.sha256(data).hexdigest()
    same = next((v for v in versions if v["sha256"] == sha and v["ext"] == ext), None)
    if same:  # identical file uploaded again: reuse the stored copy instead of duplicating it
        version = same["version"]
    else:
        if len(versions) >= MAX_CV_VERSIONS:
            raise ApiError(400, f"You already have {MAX_CV_VERSIONS} saved CV versions. Restore one of them instead.")
        version = max((v["version"] for v in versions), default=0) + 1
        get_store().set(_key(uid, f"cvv:{version}"), security.encrypt_bytes(data))
        versions.append({"version": version, "filename": name, "ext": ext, "size": len(data),
                         "sha256": sha, "uploaded_at": now_iso()})
        save(uid, "cvversions", versions)
    save(uid, "cv", {"version": version, "filename": name, "ext": ext, "size": len(data), "uploaded_at": now_iso()})
    return Response(payload=_cv_view(uid))


def _restore_cv(uid: str, version) -> Response:
    try:
        version = int(version)
    except (TypeError, ValueError):
        raise ApiError(400, "Invalid version.")
    v = next((x for x in _versions(uid) if x["version"] == version), None)
    if not v or _version_bytes(uid, version) is None:
        raise ApiError(404, "That CV version was not found.")
    save(uid, "cv", {"version": version, "filename": v["filename"], "ext": v["ext"], "size": v["size"],
                     "uploaded_at": now_iso()})
    return Response(payload=_cv_view(uid))


def delete_cv(req: Request) -> Response:
    """Stop using the current CV. Every uploaded version stays in the backup and can be restored."""
    uid = uid_of(req)
    _migrate_old_cv(uid)
    get_store().delete(_key(uid, "cv"), _key(uid, "results"))
    return Response(payload=_cv_view(uid))


def get_cvfile(req: Request) -> Response:
    uid = uid_of(req)
    want = req.query.get("v")
    if want:
        try:
            meta = next((x for x in _versions(uid) if x["version"] == int(want)), None)
        except ValueError:
            meta = None
    else:
        meta = _current_cv(uid)
    data = _version_bytes(uid, meta["version"]) if meta else None
    if data is None:
        raise ApiError(404, "No CV found.")
    safe_name = re.sub(r'[^\w.\- ]', "_", meta["filename"]) or "cv" + meta["ext"]
    return Response(body=data, content_type=CV_TYPES.get(meta["ext"], "application/octet-stream"),
                    headers=[("Content-Disposition", f'attachment; filename="{safe_name}"')])


# ------------------------------------------------------------------ endpoints: preferences
def _public_prefs(p: dict) -> dict:
    out = {k: v for k, v in p.items() if k != "jsearch_key"}
    out["has_jsearch_key"] = bool(p.get("jsearch_key"))
    out["schedule"] = schedule.clean(p.get("schedule"))
    out["next_run"] = schedule.next_run_iso(p.get("schedule"))
    out["region"] = vocab.region(p.get("region"))["code"]
    out["regions"] = REGION_CHOICES
    return out


def get_prefs(req: Request) -> Response:
    return Response(payload=_public_prefs(_prefs(uid_of(req))))


def put_prefs(req: Request) -> Response:
    uid = uid_of(req)
    b = req.json()
    p = _prefs(uid)
    for k, n, ln in (("extra_titles", 25, 80), ("exclude_titles", 60, 80), ("extra_skills", 60, 60),
                     ("exclude_skills", 120, 60), ("exclude_title_words", 30, 40)):
        if k in b:
            p[k] = _str_list(b[k], n, ln)
    if "max_age_days" in b:
        p["max_age_days"] = _num(b["max_age_days"], 1, 60, 30)
    if "min_score" in b:
        p["min_score"] = _num(b["min_score"], 20, 90, 40)
    for k in ("remote_anywhere", "include_unclear_region", "check_live"):
        if k in b:
            p[k] = bool(b[k])
    if "region" in b:  # only a country from our own list: it is sent on to the job sites
        code = str(b["region"] or "").upper()
        if code not in vocab.REGIONS:
            raise ApiError(400, "Please choose a country from the list.")
        p["region"] = code
    if "jsearch_key" in b:
        p["jsearch_key"] = str(b["jsearch_key"] or "").strip()[:200]
    if "schedule" in b:
        p["schedule"] = schedule.clean(b["schedule"])
    if set(b) - {"schedule"}:
        p["updated_at"] = now_iso()  # only search settings make the current job list out of date
    save(uid, "prefs", p)
    if "schedule" in b:
        schedule.reschedule(uid, p["schedule"])
        p = _prefs(uid)  # now includes the next run time
    return Response(payload=_public_prefs(p))


# ------------------------------------------------------------------ endpoints: jobs
_OLD_CHECK_NOTE = re.compile(r"\s*\(page check not possible[^)]*\)")


def _jobs_view(uid: str, res: dict | None, exempt: bool = False) -> dict:
    p = _prefs(uid)
    allowed, next_at = search_allowed(uid)
    extra = {
        "next_run": schedule.next_run_iso(p.get("schedule")),  # lets the app catch up on a missed scheduled run
        "can_search": allowed or exempt, "next_search_at": None if allowed or exempt else next_at,
        "mode": "auto" if schedule.clean(p.get("schedule"))["freq"] != "off" else "manual",
    }
    applied, removed = _applied(uid), _removed(uid)
    extra.update({"applied_count": len(applied), "removed_count": len(removed)})
    if not res:
        return {"results": None, **extra}
    meta = _current_cv(uid) or {}
    stale = _when(res["ran_at"]) < max(_when(meta.get("uploaded_at", "")), _when(p.get("updated_at", "")))
    jobs = []
    for d in res["jobs"]:
        if d["key"] in applied or d["key"] in removed:
            continue  # applied / removed jobs live on their own tabs, never in the search list
        if d.get("live"):
            d = {**d, "live": _OLD_CHECK_NOTE.sub("", d["live"])}  # lists saved before this note was dropped
        jobs.append(d)
    region = res.get("region") or vocab.region(None)["name"]  # lists saved before regions were added
    return {"results": {**res, "jobs": jobs, "region": region}, "stale": stale, **extra}


# ------------------------------------------------------------------ applied and removed jobs
# u:<uid>:applied -> encrypted {job key: snapshot of the job + applied_at}
# u:<uid>:removed -> encrypted {job key: snapshot of the job + removed_at}
# A job in either list is left out of every later search, until the user moves it back.
MAX_APPLIED = 2000
MAX_REMOVED = 2000
_APPLIED_FIELDS = ("key", "id", "title", "company", "where", "where_kind", "post_url", "apply_url", "source",
                   "score", "posted_at", "deadline", "salary")
_LISTS = {  # part: (stamp field, most kept, name used in messages)
    "applied": ("applied_at", MAX_APPLIED, "applied"),
    "removed": ("removed_at", MAX_REMOVED, "removed"),
}


def _applied(uid: str) -> dict:
    return load(uid, "applied", {})


def _removed(uid: str) -> dict:
    return load(uid, "removed", {})


def _get_list(req: Request, part: str) -> Response:
    stamp = _LISTS[part][0]
    jobs = sorted(load(uid_of(req), part, {}).values(), key=lambda d: d.get(stamp, ""), reverse=True)
    return Response(payload={"jobs": jobs})


def _post_list(req: Request, part: str) -> Response:
    """{action: "add", id} moves a job from the user's own list into this list; {action: "remove", key} undoes it."""
    stamp, most, noun = _LISTS[part]
    uid = uid_of(req)
    limit(part, uid, 600, 3600)
    body = req.json()
    items = load(uid, part, {})
    if body.get("action") == "add":
        jid = str(body.get("id") or "")[:20]
        res = load(uid, "results") or {}
        d = next((x for x in res.get("jobs", []) if x["id"] == jid), None)
        if not d:
            raise ApiError(404, "That job is no longer in your list. Run a new search and try again.")
        if d["key"] not in items and len(items) >= most:
            raise ApiError(400, f"You can keep up to {most} {noun} jobs. Clear some old ones first.")
        items[d["key"]] = {**{k: d.get(k) for k in _APPLIED_FIELDS}, "region": res.get("region") or "",
                           stamp: now_iso()}
    elif body.get("action") == "remove":
        if items.pop(str(body.get("key") or ""), None) is None:
            raise ApiError(404, f"That job is not in your {noun} list.")
    else:
        raise ApiError(400, "Invalid request.")
    save(uid, part, items)
    return Response(payload={"ok": True, f"{part}_count": len(items)})


def get_applied(req: Request) -> Response:
    return _get_list(req, "applied")


def post_applied(req: Request) -> Response:
    return _post_list(req, "applied")


def get_removed(req: Request) -> Response:
    return _get_list(req, "removed")


def post_removed(req: Request) -> Response:
    return _post_list(req, "removed")


def get_jobs(req: Request) -> Response:
    uid = uid_of(req)
    return Response(payload=_jobs_view(uid, load(uid, "results"), exempt=admin.is_admin(req.user)))


def post_jobs(req: Request) -> Response:
    uid = uid_of(req)
    limit("search", uid, 15, 3600)
    allowed, next_at = search_allowed(uid)
    if not allowed and not admin.is_admin(req.user):  # the owner may test without the daily limit
        raise ApiError(429, "You can search once a day and you've already searched today. "
                            "You can search again after midnight.")
    res = run_search(uid)
    schedule.after_search(uid, auto=False)
    return Response(payload=_jobs_view(uid, res, exempt=admin.is_admin(req.user)))


# ------------------------------------------------------------------ one search per user per day
def _local_day_start(ts: float, tz_offset: int) -> float:
    """Unix time of midnight (user's local time) of the day containing ts."""
    off = -tz_offset * 60
    local = ts + off
    return local - (local % 86400) - off


def search_allowed(uid: str) -> tuple[bool, str | None]:
    """One search (manual or automatic) per calendar day in the user's own time zone.
    Returns (allowed now?, when the next search is allowed as ISO time)."""
    last = (load(uid, "lastsearch") or {}).get("at")
    if not last:
        return True, None
    tz = schedule.clean(_prefs(uid).get("schedule"))["tz_offset"]
    tomorrow = _local_day_start(time.time(), tz) + 86400
    if last < tomorrow - 86400:
        return True, None
    return False, datetime.fromtimestamp(tomorrow, timezone.utc).isoformat(timespec="seconds")


def run_search(uid: str, auto: bool = False) -> dict:
    """Search every source with the user's CURRENT CV and save the new job list (manual or scheduled)."""
    p = _prefs(uid)
    meta, prof = _profile(uid, p)
    if not meta:
        raise ApiError(400, "Upload your CV first.")
    if not prof.match_titles:
        raise ApiError(400, "No job titles to search for. Add some on the My CV page.")
    cfg = _cfg(p)
    if p["jsearch_key"]:
        jkey = p["jsearch_key"]
    else:
        jkey = os.environ.get("JSEARCH_API_KEY", "")
        cfg["jsearch"]["max_requests_per_run"] = _num(os.environ.get("JSEARCH_REQUESTS_PER_SEARCH"), 0, 20, 4)
    raw, status = collect(prof, cfg, jsearch_key=jkey,
                          reliefweb_app=os.environ.get("RELIEFWEB_APPNAME", ""), timeout=COLLECT_TIMEOUT)
    jobs = dedupe(raw)
    kept, dropped, _ = filter_jobs(jobs, prof, cfg)
    sort_jobs(kept)
    hidden = _applied(uid).keys() | _removed(uid).keys()
    kept = [j for j in kept if j.key() not in hidden]  # never show a job the user applied to or removed

    seen = load(uid, "seen", {})
    today = now_iso()[:10]
    cutoff = datetime.fromtimestamp(time.time() - 120 * 86400, timezone.utc).date().isoformat()
    seen = {k: v for k, v in seen.items() if v >= cutoff}
    out = []
    for j in kept[:MAX_RESULTS]:
        d = j.to_dict()
        d["id"] = _job_id(d["key"])
        d["description"] = d["description"][:MAX_DESC]
        d["is_new"] = d["key"] not in seen
        seen.setdefault(d["key"], today)
        if not p["check_live"]:
            d["live"] = "not checked"
        elif not _checkable(d["post_url"]):
            d["live"] = "not checked: this site can't be checked automatically"
        out.append(d)
    res = {
        "ran_at": now_iso(), "cv_filename": meta["filename"], "cv_uploaded_at": meta["uploaded_at"],
        "region": vocab.region(p["region"])["name"],
        "titles_searched": prof.search_titles, "scanned": len(jobs), "total_matches": len(kept),
        "sources": status, "dropped": dict(dropped.most_common()), "removed_expired": 0, "jobs": out,
        "auto": auto,
    }
    save(uid, "results", res)
    save(uid, "seen", seen)
    save(uid, "lastsearch", {"at": time.time(), "auto": auto})
    return res


def post_check(req: Request) -> Response:
    uid = uid_of(req)
    limit("check", uid, 400, 3600)
    ids = _str_list(req.json().get("ids"), MAX_CHECK_BATCH, 20)
    res = load(uid, "results")
    if not res or not ids:
        return Response(payload={"updated": {}, "removed": []})
    by_id = {d["id"]: d for d in res["jobs"]}
    todo = []
    for i in ids:  # only jobs from this user's own list – never arbitrary URLs
        d = by_id.get(i)
        if d and not d["live"]:
            j = Job(source=d["source"], title="", company="", post_url=d["post_url"],
                    apply_url="" if d["apply_url"] == d["post_url"] else d["apply_url"],
                    expires_at=parse_dt(d.get("expires_at")))
            j.description = i
            todo.append(j)
    if todo:
        check_live(todo, delay=1.0, workers=8, log=lambda *_: None, deadline=time.time() + CHECK_BUDGET)
    updated, removed = {}, []
    for j in todo:
        if not j.live:
            continue  # not reached in time; the browser will ask again
        d = by_id[j.description]
        if j.live.startswith("expired"):
            removed.append(d["id"])
            continue
        d["live"] = j.live
        if j.apply_url:
            d["apply_url"] = j.apply_url
        updated[d["id"]] = {"live": d["live"], "apply_url": d["apply_url"]}
    if updated or removed:
        latest = load(uid, "results")  # re-read: don't overwrite a newer search
        if latest and latest["ran_at"] == res["ran_at"]:
            gone = set(removed)
            latest["jobs"] = [{**d, **updated.get(d["id"], {})} for d in latest["jobs"] if d["id"] not in gone]
            latest["removed_expired"] = latest.get("removed_expired", 0) + len(gone)
            save(uid, "results", latest)
    return Response(payload={"updated": updated, "removed": removed})


# ------------------------------------------------------------------ endpoints: account
def delete_account(req: Request) -> Response:
    """Permanent, user-requested deletion: account, preferences, job lists and every CV version."""
    uid = uid_of(req)
    versions = load(uid, "cvversions", [])
    keys = [_key(uid, p) for p in ("account", "cv", "cvdata", "cvversions", "prefs", "results", "seen", "sessions", "applied", "removed", "lastsearch")]
    keys += [_key(uid, f"cvv:{v['version']}") for v in versions]
    # end every session of this account (other devices too), not only this browser's
    keys += ["sess:" + h for h in get_store().smembers(_key(uid, "sessions"))]
    token = middleware.session_token(req)
    if token:
        keys.append("sess:" + security.token_hash(token))
    get_store().delete(*keys)
    admin.unindex_user(uid)
    schedule.unschedule(uid)
    return Response(payload={"ok": True}, headers=[middleware.session_cookie(req, "", 0)])


ROUTES = {
    ("config", "GET"): get_config,
    ("auth", "POST"): post_auth,
    ("me", "GET"): get_me,
    ("cv", "GET"): get_cv, ("cv", "POST"): post_cv, ("cv", "DELETE"): delete_cv,
    ("cvfile", "GET"): get_cvfile,
    ("prefs", "GET"): get_prefs, ("prefs", "PUT"): put_prefs,
    ("jobs", "GET"): get_jobs, ("jobs", "POST"): post_jobs,
    ("check", "POST"): post_check,
    ("applied", "GET"): get_applied, ("applied", "POST"): post_applied,
    ("removed", "GET"): get_removed, ("removed", "POST"): post_removed,
    ("account", "DELETE"): delete_account,
}
from . import admin, schedule  # noqa: E402  (imported here: both use the helpers defined above)
ROUTES.update(admin.ADMIN_ROUTES)
ROUTES[("cron", "GET")] = schedule.get_cron
ROUTE_NAMES = {r for r, _ in ROUTES}


def dispatch(route: str, req: Request) -> Response:
    rid, started = middleware.new_request_id(), time.time()
    try:
        resp = middleware.run(route, req, ROUTES.get((route, req.method)), route in ROUTE_NAMES)
    except (ApiError, middleware.Blocked) as e:
        resp = Response(status=e.status, payload={"error": str(e)})
    except StoreError as e:
        print(f"[{rid}] storage error: {e}")
        resp = Response(status=503, payload={"error": "The service is temporarily unavailable. Please try again soon."})
    except Exception as e:  # never leak a stack trace to the browser
        print(f"[{rid}] unexpected error: {type(e).__name__}: {e}")
        resp = Response(status=500, payload={"error": "Something went wrong on the server. Please try again."})
    middleware.harden(resp, req, rid, started, route)
    return resp


def handle_raw(route: str, method: str, path: str, headers, body: bytes, client_ip: str) -> Response:
    h = {k.lower(): v for k, v in headers.items()}
    # Vercel's edge sets these headers itself (a client can't spoof them there); anywhere else they are
    # client-controlled, so the socket address is used instead (rate limits must not be bypassable)
    if os.environ.get("VERCEL"):
        ip = h.get("x-real-ip", "") or h.get("x-forwarded-for", "").split(",")[0].strip() or client_ip
    else:
        ip = client_ip
    return dispatch(route, Request(method=method, path=path, headers=h, body=body, ip=ip))
