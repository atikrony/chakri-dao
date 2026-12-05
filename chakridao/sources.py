"""Job sources. Each function returns a list[Job].

Only official/public APIs and feeds are used. Sites whose robots.txt forbids
automated access (e.g. bdjobs.com, skill.jobs API) are deliberately NOT scraped;
Office jobs from those sites (in the user's country) reach you through JSearch (Google for Jobs).

The country-specific searches (Himalayas, JSearch, ReliefWeb) use the user's region from
cfg["location"]["region"] (a country code from vocab.REGIONS; Bangladesh when not set).
"""
from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import vocab
from .models import Job
from .util import cached, get, html_to_text, parse_dt, post, safe_url

def _region(cfg) -> dict:
    return vocab.region(cfg.get("location", {}).get("region"))


FEED_TTL = 3 * 3600   # shared public feeds: re-fetch at most every 3 hours per server
SEARCH_TTL = 3600     # per-query searches


def _salary(lo, hi, cur="", period="") -> str:
    def f(x):
        try:
            x = float(x)
            return f"{x:,.0f}" if x else ""
        except (TypeError, ValueError):
            return ""
    lo, hi = f(lo), f(hi)
    if not lo and not hi:
        return ""
    rng = f"{lo} - {hi}" if lo and hi and lo != hi else (lo or hi)
    return " ".join(x for x in [str(cur or "").strip(), rng, f"/{period}" if period else ""] if x).replace(" /", "/")


# ------------------------------------------------------------------ Himalayas
def himalayas(profile, cfg) -> list[Job]:
    """Remote jobs. First the ones the API says are open to the user's country; with remote_anywhere also all others."""
    anywhere = bool(cfg.get("location", {}).get("remote_anywhere", False))
    home = _region(cfg)["name"]
    searches = [(t, (("country", home),)) for t in profile.search_titles]
    if anywhere:
        searches += [(t, ()) for t in profile.search_titles]

    def fetch(title: str, extra: tuple) -> list[dict]:
        items_all = []
        for page in (1, 2):
            params = {"q": title, "page": page, **dict(extra)}
            data = cached(f"himalayas|{title.lower()}|{extra}|{page}", SEARCH_TTL,
                          lambda: _json_or_none(get("https://himalayas.app/jobs/api/search", params=params)))
            if not data:
                break
            items = data.get("jobs") or []
            items_all += items
            if len(items) < 20:
                break
            time.sleep(0.5)
        return items_all

    with ThreadPoolExecutor(max_workers=3) as ex:
        batches = list(ex.map(lambda a: fetch(*a), searches))
    jobs = []
    for items in batches:
        for j in items:
            regions = j.get("locationRestrictions") or []
            has_home = home.lower() in [x.lower() for x in regions]
            loc = ("Worldwide" if not regions else
                   ", ".join(regions) if len(regions) <= 6 else
                   f"{len(regions)} countries {'incl.' if has_home else 'but not'} {home}")
            jobs.append(Job(
                source="Himalayas", title=j.get("title", ""), company=j.get("companyName", ""),
                post_url=safe_url(j.get("guid")), apply_url=safe_url(j.get("applicationLink")),
                location=loc, regions=regions, timezones=j.get("timezoneRestrictions") or [], remote=True,
                posted_at=parse_dt(j.get("pubDate")), expires_at=parse_dt(j.get("expiryDate")),
                description=html_to_text(j.get("description") or j.get("excerpt")),
                salary=_salary(j.get("minSalary"), j.get("maxSalary"), j.get("currency"), j.get("salaryPeriod")),
                job_type=j.get("employmentType") or "",
            ))
    return jobs


def _json_or_none(r):
    return r.json() if r.status_code == 200 else None


def _feed_json(name: str, url: str, **kw):
    """Fetch a public feed that is identical for every user, cached for FEED_TTL."""
    def load():
        r = get(url, **kw)
        r.raise_for_status()
        return r.json()
    return cached(f"feed|{name}", FEED_TTL, load)


# ------------------------------------------------------------------ Remotive
def remotive(profile, cfg) -> list[Job]:
    """One call per run (Remotive asks for max ~4 calls/day)."""
    jobs = []
    for j in _feed_json("remotive", "https://remotive.com/api/remote-jobs").get("jobs", []):
        jobs.append(Job(
            source="Remotive", title=j.get("title", ""), company=(j.get("company_name") or "").strip(),
            post_url=safe_url(j.get("url")), location=j.get("candidate_required_location") or "", remote=True,
            posted_at=parse_dt(j.get("publication_date")), description=html_to_text(j.get("description")),
            salary=j.get("salary") or "", job_type=(j.get("job_type") or "").replace("_", " "),
        ))
    return jobs


# ------------------------------------------------------------------ Remote OK
def remoteok(profile, cfg) -> list[Job]:
    jobs = []
    for j in _feed_json("remoteok", "https://remoteok.com/api"):
        if not isinstance(j, dict) or not j.get("id"):
            continue  # first element is the legal notice
        post_url = safe_url(j.get("url"))
        apply = safe_url(j.get("apply_url"))
        jobs.append(Job(
            source="Remote OK", title=j.get("position", ""), company=j.get("company", ""),
            post_url=post_url, apply_url="" if apply == post_url else apply,
            location=j.get("location") or "", remote=True,
            posted_at=parse_dt(j.get("epoch") or j.get("date")), description=html_to_text(j.get("description")),
            salary=_salary(j.get("salary_min"), j.get("salary_max"), "USD", "year"),
        ))
    return jobs


# ------------------------------------------------------------------ Jobicy
def jobicy(profile, cfg) -> list[Job]:
    jobs = []
    for j in _feed_json("jobicy", "https://jobicy.com/api/jobs", params={"count": 100}).get("jobs", []):
        jt = j.get("jobType")
        jobs.append(Job(
            source="Jobicy", title=html_to_text(j.get("jobTitle")), company=html_to_text(j.get("companyName")),
            post_url=safe_url(j.get("url")), location=j.get("jobGeo") or "", remote=True,
            posted_at=parse_dt(j.get("pubDate")),
            description=html_to_text(j.get("jobDescription") or j.get("jobExcerpt")),
            salary=_salary(j.get("annualSalaryMin") or j.get("salaryMin"), j.get("annualSalaryMax") or j.get("salaryMax"),
                           j.get("salaryCurrency"), "year" if j.get("annualSalaryMin") else ""),
            job_type=", ".join(jt) if isinstance(jt, list) else str(jt or ""),
        ))
    return jobs


# ------------------------------------------------------------------ We Work Remotely
def weworkremotely(profile, cfg) -> list[Job]:
    def load():
        r = get("https://weworkremotely.com/remote-jobs.rss")
        r.raise_for_status()
        return r.content
    root = ET.fromstring(cached("feed|wwr", FEED_TTL, load))
    jobs = []
    for it in root.iter("item"):
        full = it.findtext("title") or ""
        company, sep, title = full.partition(": ")
        if not sep:
            company, title = "", full
        jobs.append(Job(
            source="We Work Remotely", title=title.strip(), company=company.strip(),
            post_url=safe_url(it.findtext("link") or it.findtext("guid")),
            location=(it.findtext("region") or it.findtext("country") or "").strip(), remote=True,
            posted_at=parse_dt(it.findtext("pubDate")), expires_at=parse_dt(it.findtext("expires_at")),
            description=html_to_text(it.findtext("description")), job_type=it.findtext("type") or "",
        ))
    return jobs


# ------------------------------------------------------------------ Working Nomads
def workingnomads(profile, cfg) -> list[Job]:
    jobs = []
    for j in _feed_json("workingnomads", "https://www.workingnomads.com/api/exposed_jobs/"):
        u = safe_url(j.get("url"))
        jobs.append(Job(
            source="Working Nomads", title=j.get("title", ""), company=j.get("company_name", ""),
            post_url=u, apply_url=u, location=j.get("location") or "", remote=True,
            posted_at=parse_dt(j.get("pub_date")), description=html_to_text(j.get("description")),
        ))
    return jobs


# ------------------------------------------------------------------ JSearch (Google for Jobs)
def _jsearch_usage(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def jsearch(profile, cfg, key: str, usage_file: Path | None = None) -> list[Job]:
    """Google for Jobs via RapidAPI: covers LinkedIn, Indeed, Glassdoor, bdjobs, company sites...

    Uses 1 request per query; stays inside the monthly free quota set in config.toml.
    """
    jc = cfg.get("jsearch", {})
    month = datetime.now().strftime("%Y-%m")
    usage = _jsearch_usage(usage_file) if usage_file else {}
    used = int(usage.get(month, 0))
    budget = min(int(jc.get("max_requests_per_run", 8)), int(jc.get("monthly_limit", 200)) - used)
    if budget <= 0:
        raise RuntimeError(f"monthly JSearch limit reached ({used} used in {month}); skipped")

    age = int(cfg.get("freshness", {}).get("max_age_days", 30))
    date_posted = "today" if age <= 1 else "3days" if age <= 3 else "week" if age <= 7 else "month"
    rg = _region(cfg)
    home, code = rg["name"], rg["code"]
    plan = []
    for t in profile.search_titles:
        plan.append({"query": f"{t} in {home}", "country": code.lower()})
        plan.append({"query": f"{t} remote", "country": "us", "work_from_home": "true"})
    plan = plan[:budget]

    host = "jsearch.p.rapidapi.com"
    headers = {"x-rapidapi-key": key, "x-rapidapi-host": host}
    jobs, calls = [], 0
    try:
        for p in plan:
            params = {"page": 1, "num_pages": 1, "date_posted": date_posted, **p}
            r = get(f"https://{host}/search", params=params, headers=headers, retries=1)
            calls += 1
            if r.status_code in (401, 403):
                raise RuntimeError(f"JSearch rejected the API key (HTTP {r.status_code}). "
                                   "Check the key and that you subscribed to JSearch's free plan on RapidAPI.")
            if r.status_code == 429:
                raise RuntimeError("JSearch quota/rate limit hit (HTTP 429)")
            if r.status_code != 200:
                continue
            data = r.json().get("data") or []
            for j in data:
                country = (j.get("job_country") or "").upper()
                remote = bool(j.get("job_is_remote"))
                place = j.get("job_location") or ", ".join(
                    x for x in [j.get("job_city"), j.get("job_state"), j.get("job_country")] if x)
                if country == code and home.lower() not in place.lower():
                    place = f"{place}, {home}" if place else home
                apply = safe_url(j.get("job_apply_link"))
                for opt in j.get("apply_options") or []:
                    if opt.get("is_direct") and safe_url(opt.get("apply_link")):
                        apply = safe_url(opt.get("apply_link"))
                        break
                via = j.get("job_publisher") or ""
                jobs.append(Job(
                    source=f"JSearch ({via})" if via else "JSearch",
                    title=j.get("job_title", ""), company=j.get("employer_name", ""),
                    post_url=safe_url(j.get("job_google_link")) or apply, apply_url=apply,
                    # a remote job outside the user's country: its location is the employer's, not a restriction
                    location=place if (country == code or not remote) else "",
                    hq=place, remote=remote,
                    posted_at=parse_dt(j.get("job_posted_at_timestamp") or j.get("job_posted_at_datetime_utc")),
                    expires_at=parse_dt(j.get("job_offer_expiration_timestamp")
                                        or j.get("job_offer_expiration_datetime_utc")),
                    description=html_to_text(j.get("job_description")),
                    salary=_salary(j.get("job_min_salary"), j.get("job_max_salary"),
                                   j.get("job_salary_currency"), (j.get("job_salary_period") or "").lower()),
                    job_type=j.get("job_employment_type") or "",
                ))
            time.sleep(0.6)
    finally:
        if usage_file:
            usage[month] = used + calls
            usage_file.parent.mkdir(parents=True, exist_ok=True)
            usage_file.write_text(json.dumps(usage, indent=2), encoding="utf-8")
    return jobs


# ------------------------------------------------------------------ ReliefWeb (NGO / UN / development)
def reliefweb(profile, cfg, appname: str) -> list[Job]:
    """Humanitarian & development jobs (UN, NGOs). Needs a free approved appname from ReliefWeb."""
    url = "https://api.reliefweb.int/v2/jobs"
    rg = _region(cfg)
    home = rg["name"]
    rw_home = rg.get("reliefweb") or home  # ReliefWeb spells a few countries differently ("Viet Nam")
    fields = ["title", "body", "url", "url_alias", "date.created", "date.closing", "source.name",
              "country.name", "city.name", "how_to_apply"]
    queries = [
        {"filter": {"field": "country.name", "value": rw_home}},
        {"query": {"value": '"home-based" OR "home based" OR remote OR "remote-based"', "fields": ["title", "body"]}},
    ]
    jobs = []
    for q in queries:
        body = {"limit": 200, "sort": ["date.created:desc"], "fields": {"include": fields}, **q}
        r = post(url, params={"appname": appname}, json=body)
        if r.status_code == 403:
            raise RuntimeError("ReliefWeb refused the appname (not approved yet?)")
        r.raise_for_status()
        for item in r.json().get("data", []):
            f = item.get("fields", {})
            countries = [c.get("name", "") for c in f.get("country", []) if isinstance(c, dict)]
            cities = [c.get("name", "") for c in f.get("city", []) if isinstance(c, dict)]
            text = html_to_text(f.get("body"))
            blob = (f.get("title", "") + " " + " ".join(cities) + " " + text[:3000]).lower()
            remote = bool(re.search(r"home[- ]based|remote", blob))
            if rw_home in countries:
                loc = ", ".join(cities + [home])
            elif "World" in countries:
                loc = "Worldwide"
            else:
                loc = ", ".join(cities + countries)
            how = html_to_text(f.get("how_to_apply"))
            m = re.search(r"https?://\S+", how)
            jobs.append(Job(
                source="ReliefWeb", title=f.get("title", ""),
                company=", ".join(s.get("name", "") for s in f.get("source", []) if isinstance(s, dict)),
                post_url=safe_url(f.get("url_alias") or f.get("url")),
                apply_url=safe_url(m.group(0).rstrip(").,;")) if m else "",
                location=loc, remote=remote,
                posted_at=parse_dt((f.get("date") or {}).get("created")),
                expires_at=parse_dt((f.get("date") or {}).get("closing")),
                description=text + (("\n\nHOW TO APPLY\n" + how) if how else ""),
            ))
        time.sleep(1)
    return jobs
