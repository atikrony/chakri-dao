"""HTTP API for the Chakri Khuji web app (Vercel functions in api/ and dev_server.py both use this).

Every endpoint except /api/config and /api/auth needs a signed-in user. The user is identified
ONLY from the session cookie – never from anything in the request body – so one user can never
read or change another user's data. All user data is encrypted before it is stored.

  GET    /api/config     Google client id for the sign-in button
  POST   /api/auth       {action: "login", credential} | {action: "logout"}
  GET    /api/me         who is signed in
  GET    /api/cv         CV details + titles/skills read from it
  POST   /api/cv         upload or replace the CV {filename, data: base64}
  DELETE /api/cv         remove the CV
  GET    /api/cvfile     download your own CV
  GET    /api/prefs      preferences            PUT /api/prefs   change preferences
  GET    /api/jobs       your last job list     POST /api/jobs   run a new search (reads the latest CV)
  POST   /api/check      {ids: [...]} confirm those jobs' posts are still live
  DELETE /api/account    delete your account and all your data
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
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, urlparse

from . import security
from .cv_reader import build_profile_from_text, read_bytes
from .liveness import check_live
from .models import Job
from .pipeline import collect, dedupe, filter_jobs, sort_jobs
from .store import StoreError, get_store
from .util import norm, parse_dt, safe_url

MAX_CV_BYTES = 3 * 1024 * 1024          # Vercel accepts request bodies up to 4.5 MB (base64 adds 33 %)
MAX_BODY = 4_400_000
SEARCHED_TITLES = 7
MAX_RESULTS = 150
MAX_DESC = 8000
SESSION_TTL = 7 * 24 * 3600
COLLECT_TIMEOUT = float(os.environ.get("COLLECT_TIMEOUT", "35"))
CHECK_BUDGET = float(os.environ.get("CHECK_BUDGET", "40"))
MAX_CHECK_BATCH = 30
CV_TYPES = {".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/plain",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}

# Pages we open for the live check (the job boards our sources link to).
CHECK_HOSTS = ("himalayas.app", "remotive.com", "remoteok.com", "remoteok.io", "jobicy.com",
               "weworkremotely.com", "workingnomads.com", "reliefweb.int")

DEFAULT_PREFS = {
    "extra_titles": [], "exclude_titles": [], "extra_skills": [], "exclude_skills": [],
    "max_age_days": 30, "min_score": 40, "exclude_title_words": [],
    "remote_anywhere": True, "include_unclear_region": True, "check_live": True,
    "jsearch_key": "", "updated_at": "",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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

    @property
    def secure(self) -> bool:
        return self.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"

    @property
    def cookies(self) -> dict:
        c = SimpleCookie()
        try:
            c.load(self.headers.get("cookie", ""))
        except CookieError:
            return {}
        return {k: m.value for k, m in c.items()}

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
USER_PARTS = ("account", "cv", "cvdata", "prefs", "results", "seen")


def _key(uid: str, part: str) -> str:
    return f"u:{uid}:{part}"


def load(uid: str, part: str, default=None):
    raw = get_store().get(_key(uid, part))
    return security.decrypt_json(raw) if raw else default


def save(uid: str, part: str, obj) -> None:
    get_store().set(_key(uid, part), security.encrypt_json(obj))


def limit(bucket: str, ident: str, n: int, window: int) -> None:
    """Rate limit shared by all server instances (counts live in the store)."""
    slot = int(time.time() // window)
    if get_store().incr(f"rl:{bucket}:{ident}:{slot}", window + 5) > n:
        raise ApiError(429, "Too many requests – please wait a little and try again.")


# ------------------------------------------------------------------ sessions
def cookie_name(req: Request) -> str:
    return "__Host-ck_session" if req.secure else "ck_session"


def _cookie(req: Request, value: str, max_age: int) -> tuple[str, str]:
    c = f"{cookie_name(req)}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
    return ("Set-Cookie", c + ("; Secure" if req.secure else ""))


def current_session(req: Request) -> tuple[str, dict] | None:
    token = req.cookies.get(cookie_name(req), "")
    if not token or len(token) > 100:
        return None
    raw = get_store().get("sess:" + security.token_hash(token))
    if not raw:
        return None
    return token, security.decrypt_json(raw)


def require_user(req: Request) -> dict:
    s = current_session(req)
    if not s:
        raise ApiError(401, "Please sign in.")
    return s[1]


def public_user(sess: dict) -> dict:
    return {"email": sess.get("email", ""), "name": sess.get("name", ""), "picture": safe_url(sess.get("picture"))}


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
        "location": {"remote_anywhere": p["remote_anywhere"], "include_unclear_region": p["include_unclear_region"]},
        "sources": {},
        "jsearch": {"monthly_limit": 10**9, "max_requests_per_run": 8},
    }


def _profile(uid: str, p: dict):
    """Read the user's CURRENT CV and apply their own title/skill edits."""
    meta = load(uid, "cv")
    raw = get_store().get(_key(uid, "cvdata"))
    if not meta or not raw:
        return None, None
    text = read_bytes(security.decrypt_bytes(raw), meta["ext"])
    prof = build_profile_from_text(text, _cfg(p), meta["filename"])
    gone = {norm(s) for s in p["exclude_skills"]}
    prof.skills = [s for s in prof.skills if norm(s) not in gone][:80]
    return meta, prof


def _cv_view(uid: str) -> dict:
    p = _prefs(uid)
    meta, prof = _profile(uid, p)
    if not meta:
        return {"cv": None}
    warning = ""
    if prof.word_count < 30:
        warning = ("Very little text could be read from this file. If it is a scanned image, upload a "
                   "text PDF or DOCX, or add job titles and skills by hand.")
    elif not prof.match_titles:
        warning = "No job titles were recognised. Add the job titles you want below."
    return {
        "cv": {k: meta[k] for k in ("filename", "size", "uploaded_at")},
        "profile": {"titles": prof.match_titles, "skills": prof.skills, "searched_count": SEARCHED_TITLES,
                    "word_count": prof.word_count, "warning": warning},
        "edits": {k: p[k] for k in ("extra_titles", "exclude_titles", "extra_skills", "exclude_skills")},
    }


def _job_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _checkable(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in CHECK_HOSTS)


# ------------------------------------------------------------------ endpoints
def get_config(req: Request) -> Response:
    return Response(payload={
        "google_client_id": os.environ.get("GOOGLE_CLIENT_ID", ""),
        "dev_login": _dev_login_allowed(),
    })


def _dev_login_allowed() -> bool:
    return os.environ.get("DEV_LOGIN") == "1" and not os.environ.get("VERCEL")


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
        s = current_session(req)
        if s:
            get_store().delete("sess:" + security.token_hash(s[0]))
        return Response(payload={"ok": True}, headers=[_cookie(req, "", 0)])
    if action not in ("login", "dev"):
        raise ApiError(400, "Invalid request.")
    limit("login", req.ip or "?", 30, 600)
    if action == "dev":
        if not _dev_login_allowed():
            raise ApiError(403, "Not available.")
        email = str(body.get("email") or "").strip().lower()[:120]
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ApiError(400, "Enter an email address.")
        info = {"sub": "dev:" + email, "email": email, "name": email.split("@")[0], "picture": ""}
    else:
        credential = str(body.get("credential") or "")
        if not credential or len(credential) > 5000:
            raise ApiError(400, "Invalid request.")
        info = _verify_google(credential)

    uid = security.user_id(info["sub"])
    account = load(uid, "account", {}) or {"created_at": now_iso()}
    account.update({"email": info.get("email", ""), "name": info.get("name", ""),
                    "picture": info.get("picture", ""), "last_login": now_iso()})
    save(uid, "account", account)
    token = security.new_token()
    sess = {"uid": uid, "email": account["email"], "name": account["name"], "picture": account["picture"],
            "created": now_iso()}
    get_store().set("sess:" + security.token_hash(token), security.encrypt_json(sess), SESSION_TTL)
    return Response(payload={"user": public_user(sess), "has_cv": bool(load(uid, "cv"))},
                    headers=[_cookie(req, token, SESSION_TTL)])


def get_me(req: Request) -> Response:
    s = current_session(req)
    if not s:
        return Response(payload={"user": None})  # not signed in (a normal answer, not an error)
    sess = s[1]
    meta = load(sess["uid"], "cv")
    return Response(payload={"user": public_user(sess), "has_cv": bool(meta),
                             "cv": {k: meta[k] for k in ("filename", "uploaded_at")} if meta else None})


def get_cv(req: Request) -> Response:
    return Response(payload=_cv_view(require_user(req)["uid"]))


def post_cv(req: Request) -> Response:
    uid = require_user(req)["uid"]
    limit("upload", uid, 30, 3600)
    body = req.json()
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
    get_store().set(_key(uid, "cvdata"), security.encrypt_bytes(data))
    save(uid, "cv", {"filename": name, "ext": ext, "size": len(data), "uploaded_at": now_iso()})
    return Response(payload=_cv_view(uid))


def delete_cv(req: Request) -> Response:
    uid = require_user(req)["uid"]
    get_store().delete(_key(uid, "cv"), _key(uid, "cvdata"), _key(uid, "results"))
    return Response(payload={"cv": None})


def get_cvfile(req: Request) -> Response:
    uid = require_user(req)["uid"]
    meta = load(uid, "cv")
    raw = get_store().get(_key(uid, "cvdata"))
    if not meta or not raw:
        raise ApiError(404, "No CV uploaded.")
    safe_name = re.sub(r'[^\w.\- ]', "_", meta["filename"]) or "cv" + meta["ext"]
    return Response(body=security.decrypt_bytes(raw), content_type=CV_TYPES.get(meta["ext"], "application/octet-stream"),
                    headers=[("Content-Disposition", f'attachment; filename="{safe_name}"')])


def _public_prefs(p: dict) -> dict:
    out = {k: v for k, v in p.items() if k != "jsearch_key"}
    out["has_jsearch_key"] = bool(p.get("jsearch_key"))
    return out


def get_prefs(req: Request) -> Response:
    return Response(payload=_public_prefs(_prefs(require_user(req)["uid"])))


def put_prefs(req: Request) -> Response:
    uid = require_user(req)["uid"]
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
    if "jsearch_key" in b:
        p["jsearch_key"] = str(b["jsearch_key"] or "").strip()[:200]
    p["updated_at"] = now_iso()
    save(uid, "prefs", p)
    return Response(payload=_public_prefs(p))


def _jobs_view(uid: str, res: dict | None) -> dict:
    if not res:
        return {"results": None}
    meta = load(uid, "cv") or {}
    p = _prefs(uid)
    stale = res["ran_at"] < max(meta.get("uploaded_at", ""), p.get("updated_at", ""))
    return {"results": res, "stale": stale}


def get_jobs(req: Request) -> Response:
    uid = require_user(req)["uid"]
    return Response(payload=_jobs_view(uid, load(uid, "results")))


def post_jobs(req: Request) -> Response:
    uid = require_user(req)["uid"]
    limit("search", uid, 15, 3600)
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
        "titles_searched": prof.search_titles, "scanned": len(jobs), "total_matches": len(kept),
        "sources": status, "dropped": dict(dropped.most_common()), "removed_expired": 0, "jobs": out,
    }
    save(uid, "results", res)
    save(uid, "seen", seen)
    return Response(payload=_jobs_view(uid, res))


def post_check(req: Request) -> Response:
    uid = require_user(req)["uid"]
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


def delete_account(req: Request) -> Response:
    sess = require_user(req)
    uid = sess["uid"]
    get_store().delete(*[_key(uid, part) for part in USER_PARTS])
    token = req.cookies.get(cookie_name(req), "")
    if token:
        get_store().delete("sess:" + security.token_hash(token))
    return Response(payload={"ok": True}, headers=[_cookie(req, "", 0)])


ROUTES = {
    ("config", "GET"): get_config,
    ("auth", "POST"): post_auth,
    ("me", "GET"): get_me,
    ("cv", "GET"): get_cv, ("cv", "POST"): post_cv, ("cv", "DELETE"): delete_cv,
    ("cvfile", "GET"): get_cvfile,
    ("prefs", "GET"): get_prefs, ("prefs", "PUT"): put_prefs,
    ("jobs", "GET"): get_jobs, ("jobs", "POST"): post_jobs,
    ("check", "POST"): post_check,
    ("account", "DELETE"): delete_account,
}
ROUTE_NAMES = {r for r, _ in ROUTES}


def dispatch(route: str, req: Request) -> Response:
    try:
        fn = ROUTES.get((route, req.method))
        if fn is None:
            raise ApiError(405 if route in ROUTE_NAMES else 404, "Not found.")
        if req.method not in ("GET", "HEAD"):
            # CSRF protection: browsers can't add this header cross-site without CORS (which we don't allow)
            if req.headers.get("x-ck") != "1":
                raise ApiError(403, "Invalid request.")
            origin = req.headers.get("origin")
            if origin and urlparse(origin).netloc != req.headers.get("host", ""):
                raise ApiError(403, "Invalid request.")
        return fn(req)
    except ApiError as e:
        return Response(status=e.status, payload={"error": str(e)})
    except StoreError as e:
        print(f"[{route}] storage error: {e}")
        return Response(status=503, payload={"error": "The service is temporarily unavailable. Please try again soon."})
    except Exception as e:  # never leak a stack trace to the browser
        print(f"[{route}] unexpected error: {type(e).__name__}: {e}")
        return Response(status=500, payload={"error": "Something went wrong on the server. Please try again."})


def handle_raw(route: str, method: str, path: str, headers, body: bytes, client_ip: str) -> Response:
    h = {k.lower(): v for k, v in headers.items()}
    fwd = h.get("x-forwarded-for", "")
    ip = fwd.split(",")[0].strip() or h.get("x-real-ip", "") or client_ip
    return dispatch(route, Request(method=method, path=path, headers=h, body=body, ip=ip))
