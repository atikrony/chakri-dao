"""The search pipeline shared by the command line tool and the web app."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

from . import sources
from .filters import Scorer, check_fresh, classify_location
from .models import Job

SOURCE_NAMES = {
    "himalayas": "Himalayas",
    "remotive": "Remotive",
    "remoteok": "Remote OK",
    "jobicy": "Jobicy",
    "weworkremotely": "We Work Remotely",
    "workingnomads": "Working Nomads",
    "jsearch": "JSearch (Google for Jobs)",
    "reliefweb": "ReliefWeb (UN/NGO)",
}


def collect(profile, cfg: dict, *, jsearch_key: str = "", reliefweb_app: str = "",
            jsearch_usage: Path | None = None, timeout: float | None = None,
            log=lambda *_: None) -> tuple[list[Job], dict[str, str]]:
    """Fetch jobs from every enabled source in parallel. Returns (jobs, status per source)."""
    srcs = cfg.get("sources", {})
    plan = {
        "himalayas": lambda: sources.himalayas(profile, cfg),
        "remotive": lambda: sources.remotive(profile, cfg),
        "remoteok": lambda: sources.remoteok(profile, cfg),
        "jobicy": lambda: sources.jobicy(profile, cfg),
        "weworkremotely": lambda: sources.weworkremotely(profile, cfg),
        "workingnomads": lambda: sources.workingnomads(profile, cfg),
        "jsearch": (lambda: sources.jsearch(profile, cfg, jsearch_key, jsearch_usage)) if jsearch_key else None,
        "reliefweb": (lambda: sources.reliefweb(profile, cfg, reliefweb_app)) if reliefweb_app else None,
    }
    status: dict[str, str] = {}
    futures = {}
    ex = ThreadPoolExecutor(max_workers=len(plan))
    try:
        for key, fn in plan.items():
            name = SOURCE_NAMES[key]
            if not srcs.get(key, True):
                status[name] = "turned off"
            elif fn is None:
                status[name] = "skipped – no API key"
                log(f"  {name:<28} skipped (no key)")
            else:
                futures[ex.submit(fn)] = name
        wait(futures, timeout=timeout)
        raw: list[Job] = []
        for fut, name in futures.items():
            if not fut.done():
                status[name] = "too slow this time – skipped"
                log(f"  {name:<28} timed out")
                continue
            try:
                got = fut.result()
            except Exception as e:  # one broken source must not stop the search
                status[name] = f"failed: {e}"
                log(f"  {name:<28} FAILED: {e}")
                continue
            raw += got
            status[name] = f"{len(got)} jobs fetched"
            log(f"  {name:<28} {len(got):>4} jobs")
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return raw, status


def dedupe(raw: list[Job]) -> list[Job]:
    merged: dict[str, Job] = {}
    for j in raw:
        if not j.title or not j.post_url:
            continue
        k = j.key()
        if k in merged:
            m = merged[k]
            if j.source != m.source and j.source not in m.also_on:
                m.also_on.append(j.source)
            if len(j.description) > len(m.description):
                m.description = j.description
            m.apply_url = m.apply_url or j.apply_url
            m.expires_at = m.expires_at or j.expires_at
            m.salary = m.salary or j.salary
        else:
            merged[k] = j
    return list(merged.values())


def bucket(reason: str) -> str:
    """Group detailed reasons for the summary table."""
    if reason.startswith("remote, restricted to"):
        return "remote, but only for other countries/regions"
    if "description says" in reason:
        return "remote, but description limits location"
    if "title says" in reason:
        return "remote, but title names another country/region"
    if reason.startswith("title contains excluded word"):
        return "title has an excluded word"
    return reason


def filter_jobs(jobs: list[Job], profile, cfg: dict) -> tuple[list[Job], Counter, list[tuple]]:
    """Apply location, freshness and relevance rules. Returns (kept, dropped counts, dropped rows)."""
    s, loc = cfg.get("search", {}), cfg.get("location", {})
    max_age = int(cfg.get("freshness", {}).get("max_age_days", 30))
    scorer = Scorer(profile, s.get("exclude_title_words", []))
    min_score = int(s.get("min_score", 40))
    include_unclear = bool(loc.get("include_unclear_region", True))
    remote_anywhere = bool(loc.get("remote_anywhere", True))
    region = loc.get("region")  # the user's home country code; None = Bangladesh
    dropped: Counter = Counter()
    rows, kept = [], []
    for j in jobs:
        reason = (scorer.excluded(j) or classify_location(j, include_unclear, remote_anywhere, region)
                  or check_fresh(j, max_age))
        if not reason:
            j.score = scorer.score(j)
            if j.score < min_score:
                reason = "not relevant to the CV"
        if reason:
            dropped[bucket(reason)] += 1
            rows.append((j.source, j.title, j.company, j.location, reason, j.post_url))
        else:
            kept.append(j)
    return kept, dropped, rows


def sort_jobs(jobs: list[Job]) -> None:
    """Jobs that clearly accept the user's country first, then the rest; best match, then newest, first."""
    kind_rank = {"remote": 0, "local": 0, "bangladesh": 0, "remote_unclear": 1, "remote_other": 1}
    jobs.sort(key=lambda j: (kind_rank.get(j.where_kind, 2), -j.score,
                             -(j.posted_at.timestamp() if j.posted_at else 0)))
