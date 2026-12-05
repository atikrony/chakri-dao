"""Scheduled (automatic) job searches.

Each user picks a search mode: manual, or automatic every day / 2 days / 3 days / week / 2 weeks at an
hour of THEIR local time. When an automatic search finishes, the user gets an email (see mailer.py).
Every user can search once per day in total (manual or automatic), see web.search_allowed().
The next run time is kept in the user's preferences and in one sorted set ("sched:due", score = unix
time), so the cron endpoint can find who is due without reading every account.

  GET /api/cron   called by Vercel Cron (and/or an external pinger) with
                  "Authorization: Bearer <CRON_SECRET>". Runs the searches that are due.

Vercel Hobby only allows a once-a-day cron, so for exact hours also call /api/cron every hour from a
free external scheduler (see README). If a run is missed, the app catches up when the user opens it.
"""
from __future__ import annotations

import hmac
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import mailer, web
from .store import get_store

QUEUE = "sched:due"
FREQS = {"off": 0, "daily": 1, "2days": 2, "3days": 3, "weekly": 7, "2weeks": 14}   # "off" = manual mode
DEFAULT = {"freq": "off", "hour": 9, "tz_offset": -360, "email": True}   # 9:00 Bangladesh time (UTC+6)
CRON_BATCH = max(1, min(5, int(os.environ.get("CRON_BATCH", "3"))))  # searches run in parallel per call
RETRY_AFTER = 3600


def clean(s) -> dict:
    """Only the fields a user may set, validated."""
    s = s if isinstance(s, dict) else {}
    freq = s.get("freq") if s.get("freq") in FREQS else DEFAULT["freq"]
    return {"freq": freq, "hour": web._num(s.get("hour"), 0, 23, DEFAULT["hour"]),
            "tz_offset": web._num(s.get("tz_offset"), -840, 840, DEFAULT["tz_offset"]),
            "email": bool(s.get("email", DEFAULT["email"]))}


def _next_slot(s: dict, after: float) -> float:
    """First time strictly after `after` (unix seconds) when the user's local clock shows <hour>:00.
    tz_offset is the browser's getTimezoneOffset(): minutes BEHIND UTC (Bangladesh = -360)."""
    off = -s["tz_offset"] * 60
    local = after + off
    slot = local - (local % 86400) + s["hour"] * 3600
    if slot <= local:
        slot += 86400
    return slot - off


def next_run_iso(s) -> str | None:
    ts = (s or {}).get("next_run") if isinstance(s, dict) else None
    if not ts or clean(s)["freq"] == "off":
        return None
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _store_next(uid: str, s: dict, ts: float | None) -> None:
    p = web.load(uid, "prefs", {})
    p["schedule"] = {**clean(s), "next_run": ts}
    web.save(uid, "prefs", p)
    if ts:
        get_store().zadd(QUEUE, ts, uid)
    else:
        get_store().zrem(QUEUE, uid)


def reschedule(uid: str, s: dict) -> None:
    """The user changed their schedule: the next run is the next matching hour from now."""
    s = clean(s)
    _store_next(uid, s, _next_slot(s, time.time()) if s["freq"] != "off" else None)


def after_search(uid: str, auto: bool) -> None:
    """A search finished. A scheduled run (or a manual search made once the scheduled time has passed)
    moves the schedule on; a manual search before the scheduled time leaves it alone."""
    raw = web.load(uid, "prefs", {}).get("schedule")
    s = clean(raw)
    if s["freq"] == "off":
        return
    now = time.time()
    due = (raw or {}).get("next_run") or 0
    if auto or due <= now:
        _store_next(uid, s, _next_slot(s, now + (FREQS[s["freq"]] - 1) * 86400))


def unschedule(uid: str) -> None:
    get_store().zrem(QUEUE, uid)


# ------------------------------------------------------------------ cron endpoint
def _authorized(req) -> bool:
    secret = os.environ.get("CRON_SECRET", "")
    if len(secret) < 16:
        return False  # not configured: the endpoint does not exist
    return hmac.compare_digest(req.headers.get("authorization", ""), "Bearer " + secret)


def _run_one(uid: str) -> str:
    account = web.load(uid, "account")
    if not account:
        unschedule(uid)
        return "gone"
    if not web.search_allowed(uid)[0]:
        after_search(uid, auto=True)  # already searched today (once a day): that search counts for this slot
        return "skipped"
    try:
        res = web.run_search(uid, auto=True)
    except web.ApiError:
        after_search(uid, auto=True)  # no CV / no titles: skip this slot, try at the next one
        return "skipped"
    except Exception as e:  # a source or the database failed: the claim makes it retry in an hour
        print(f"cron: search failed: {type(e).__name__}")
        return "failed"
    after_search(uid, auto=True)
    _email(uid, account, res)
    return "ok"


def _email(uid: str, account: dict, res: dict) -> None:
    """Tell the user the automatic search is done (their own verified address; no CV data)."""
    if not clean(web.load(uid, "prefs", {}).get("schedule"))["email"] or not mailer.configured():
        return
    hidden = web._applied(uid).keys() | web._removed(uid).keys()
    jobs = [j for j in res.get("jobs", []) if j["key"] not in hidden]
    try:
        mailer.search_done(account.get("email", ""), account.get("name", ""), len(jobs),
                           sum(1 for j in jobs if j.get("is_new")), jobs[:5])
    except Exception as e:
        print(f"cron: email failed: {type(e).__name__}")  # never log the address


def get_cron(req) -> web.Response:
    if not _authorized(req):
        raise web.ApiError(404, "Not found.")
    now = time.time()
    due = get_store().zdue(QUEUE, now, CRON_BATCH)
    for uid in due:  # claim first, so an overlapping call doesn't run the same user twice
        get_store().zadd(QUEUE, now + RETRY_AFTER, uid)
    results = []
    if due:
        with ThreadPoolExecutor(max_workers=len(due)) as ex:
            results = list(ex.map(_run_one, due))
    left = len(get_store().zdue(QUEUE, time.time(), 1000))
    return web.Response(payload={"ran": len(due), "ok": results.count("ok"), "skipped": results.count("skipped"),
                                 "failed": results.count("failed"), "still_due": left})
