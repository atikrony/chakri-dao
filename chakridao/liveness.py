"""Open each job post page to confirm it is still live and find its Apply link.

Polite by design: respects robots.txt, one request at a time per website, 1.5 s apart.
"""
from __future__ import annotations

import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from . import vocab
from .models import Job
from .util import USER_AGENT, cached, get, host_of, safe_url

_BAD_APPLY = re.compile(r"(login|log-in|signin|sign-in|signup|sign-up|register|subscribe|post-a-job|pricing|"
                        r"hire|employer|premium|/job-alert)", re.I)
_LISTING_PATHS = {"", "/", "/jobs", "/remote-jobs", "/careers", "/job", "/search"}


def _robots(host_url: str) -> RobotFileParser | None:
    """Return a parser, or None meaning 'not allowed / unknown' (be conservative). Cached 6 h."""
    return cached(f"robots|{host_url}", 6 * 3600, lambda: _load_robots(host_url))


def _load_robots(host_url: str) -> RobotFileParser | None:
    rp = RobotFileParser()
    try:
        r = get(host_url + "/robots.txt", timeout=15, retries=0)
    except Exception:
        return None
    if r.status_code in (404, 410):
        rp.parse([])
        return rp
    if r.status_code != 200:
        return None
    rp.parse(r.text.splitlines())
    return rp


_BAD_LABEL = re.compile(r"\b(auto|ai|copilot|unlock|premium|meet|alert|similar|more jobs)\b", re.I)


def _find_apply(soup: BeautifulSoup, base: str) -> str:
    """The page's real 'Apply' button: an employer link, or this job's own redirect link."""
    base_host = urlparse(base).netloc.lower()
    last_seg = urlparse(base).path.rstrip("/").rsplit("/", 1)[-1]
    job_ids = set(re.findall(r"\d{5,}", last_seg))
    same_host = ""
    for a in soup.find_all("a", href=True):
        label = a.get_text(" ", strip=True)
        if not label or len(label) > 40 or not re.search(r"\bapply\b", label, re.I) or _BAD_LABEL.search(label):
            continue
        href = safe_url(urljoin(base, a["href"]))
        if not href or href.split("#")[0] == base.split("#")[0] or _BAD_APPLY.search(href) \
                or re.search(r"copilot|career-services|premium", href, re.I):
            continue
        if urlparse(href).netloc.lower() != base_host:
            return href  # employer / ATS link
        if not same_host and job_ids and any(i in href for i in job_ids):
            same_host = href  # e.g. remoteok.com/l/<job id> -> redirects to the employer
    return same_host


def _check_one(job: Job) -> None:
    url = job.post_url
    r = get(url, timeout=25, retries=1, allow_redirects=True)
    if r.status_code in (404, 410):
        job.live = "expired: page gone (HTTP %d)" % r.status_code
        return
    if r.status_code != 200:
        job.live = f"unverified: site answered HTTP {r.status_code}"
        return
    final = r.url
    o, f = urlparse(url), urlparse(final)
    if r.history and o.netloc == f.netloc and f.path.rstrip("/") in _LISTING_PATHS and o.path.rstrip("/") not in _LISTING_PATHS:
        job.live = "expired: redirected to the job list"
        return
    ctype = r.headers.get("content-type", "")
    if "html" not in ctype:
        job.live = "live"
        return
    soup = BeautifulSoup(r.text[:2_000_000], "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ")).lower()
    hit = next((m for m in vocab.EXPIRED_MARKERS if m in text), None)
    if hit:
        job.live = f"expired: page says '{hit}'"
        return
    job.live = "live"
    if not job.apply_url or job.apply_url == job.post_url:
        found = _find_apply(soup, final)
        if found:
            job.apply_url = found


def check_live(jobs: list[Job], delay: float = 1.5, workers: int = 6, log=print,
               deadline: float | None = None) -> None:
    """Check each job's post page. With a deadline (time.time() value), jobs not reached in
    time are left with job.live == "" so the caller can check them in a later call."""
    by_host: dict[str, list[Job]] = defaultdict(list)
    for j in jobs:
        if j.post_url:
            by_host[host_of(j.post_url)].append(j)
        else:
            j.live = "unverified: no post link"

    def late() -> bool:
        return deadline is not None and time.time() > deadline

    def run_host(host: str, items: list[Job]):
        if late():
            return
        scheme = urlparse(items[0].post_url).scheme
        rp = _robots(f"{scheme}://{host}")
        blocked, fetched = 0, 0
        for i, j in enumerate(items):
            if late():
                break  # j.live stays "" -> not checked yet
            if rp is None or not rp.can_fetch(USER_AGENT, j.post_url):
                j.live = "unverified: site does not allow automated checks"
                continue
            if fetched >= 3 and blocked == fetched:
                j.live = "unverified: site blocks automated checks"  # stop knocking on a site that refuses
                continue
            try:
                _check_one(j)
            except Exception as e:  # network trouble: keep the job but say we could not verify
                j.live = f"unverified: {type(e).__name__}"
            fetched += 1
            if re.search(r"HTTP (401|403|429)", j.live):
                blocked += 1
            if i < len(items) - 1 and not late():
                time.sleep(delay)
        note = f" (site blocks checks; stopped after {fetched})" if fetched >= 3 and blocked == fetched else ""
        log(f"   {len(items):>3} page(s) on {host}{note}")

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(lambda kv: run_host(*kv), by_host.items()))

    # Page could not be opened (site blocks bots, timeout...). The job is still in the source's
    # live feed – these feeds drop expired jobs – so keep it, but say exactly what was verified.
    for j in jobs:
        if j.live.startswith("unverified"):
            why = j.live.split(":", 1)[1].strip() if ":" in j.live else "unknown"
            until = f" until {j.expires_at:%d %b %Y}" if j.expires_at else ""
            j.live = f"active in {j.source} feed{until} (page check not possible: {why})"
