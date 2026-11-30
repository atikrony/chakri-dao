"""Shared helpers: HTTP, dates, HTML-to-text, text normalisation."""
from __future__ import annotations

import re
import threading
import time
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "ChakriKhuji/2.0 (job search for individual users, low volume)"
)
TIMEOUT = 25
_local = threading.local()
_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()


def cached(key: str, ttl: float, fn):
    """Remember fn()'s result for ttl seconds (per server instance).

    Public feeds are the same for every user, so one fetch serves many searches
    and keeps us polite to the job sites (e.g. Remotive asks for ~4 calls a day).
    """
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = fn()
    if value is None:  # failed fetch: don't remember it, try again next time
        return None
    with _cache_lock:
        _cache[key] = (time.time(), value)
        if len(_cache) > 500:  # keep memory bounded
            for k, _ in sorted(_cache.items(), key=lambda kv: kv[1][0])[:100]:
                _cache.pop(k, None)
    return value


def session() -> requests.Session:
    s = getattr(_local, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en"})
        _local.s = s
    return s


def get(url, *, params=None, headers=None, timeout=TIMEOUT, retries=2, **kw) -> requests.Response:
    last_err = None
    for attempt in range(retries + 1):
        try:
            r = session().get(url, params=params, headers=headers, timeout=timeout, **kw)
            if r.status_code in (429, 502, 503, 504) and attempt < retries:
                time.sleep(3 * (attempt + 1))
                continue
            return r
        except requests.RequestException as e:
            last_err = e
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
    raise last_err


def post(url, *, json=None, params=None, headers=None, timeout=TIMEOUT) -> requests.Response:
    return session().post(url, json=json, params=params, headers=headers, timeout=timeout)


def safe_url(u: str | None) -> str:
    """Only keep http(s) links (feeds are untrusted)."""
    if not u:
        return ""
    u = str(u).strip()
    return u if urlparse(u).scheme in ("http", "https") else ""


# ---------------------------------------------------------------- dates
def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_dt(value) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
            v = float(value)
            if v > 1e12:  # milliseconds
                v /= 1000
            return datetime.fromtimestamp(v, tz=timezone.utc)
        s = str(value).strip()
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DEADLINE_KW = re.compile(
    r"(application\s+deadline|deadline\s+(?:for|to)\s+appl\w*|deadline|apply\s+(?:by|before|until|no\s+later\s+than)"
    r"|closing\s+date|applications?\s+(?:will\s+)?close[sd]?(?:\s+on)?|last\s+date(?:\s+(?:of|for|to)\s+(?:application|apply|submission))?"
    r"|submission\s+deadline|open\s+until)",
    re.I,
)
_DATE_PATTERNS = [
    (re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MON + r",?\s+(\d{4})", re.I), "dmy"),
    (re.compile(_MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.I), "mdy"),
    (re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})"), "iso"),
    (re.compile(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})"), "num"),
]


def _parse_date_fragment(s: str) -> date | None:
    best = None
    for pat, kind in _DATE_PATTERNS:
        m = pat.search(s)
        if not m or (best and m.start() >= best[0]):
            continue
        try:
            if kind == "dmy":
                d = date(int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1)))
            elif kind == "mdy":
                d = date(int(m.group(3)), _MONTHS[m.group(1).lower()[:3]], int(m.group(2)))
            elif kind == "iso":
                d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            else:
                a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
                day, mon = (a, b) if b <= 12 else (b, a)  # day-first unless impossible
                d = date(y, mon, day)
        except (ValueError, KeyError):
            continue
        best = (m.start(), d)
    return best[1] if best else None


def find_deadline(text: str) -> date | None:
    """Find an application deadline written in the job description."""
    if not text:
        return None
    for m in _DEADLINE_KW.finditer(text):
        frag = text[m.end(): m.end() + 45]
        d = _parse_date_fragment(frag)
        if d and 2000 < d.year < 2100:
            return d
    return None


# ---------------------------------------------------------------- text
def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    raw = str(raw)
    if "<" not in raw:
        text = BeautifulSoup(raw, "html.parser").get_text()
    else:
        soup = BeautifulSoup(raw, "html.parser")
        for t in soup(["script", "style", "img", "svg", "iframe"]):
            t.decompose()
        for br in soup.find_all("br"):
            br.replace_with("\n")
        for li in soup.find_all("li"):
            li.insert_before("\n• ")
            li.insert_after("\n")
        for tag in soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "ul", "ol", "section", "table"]):
            tag.insert_before("\n")
            tag.insert_after("\n")
        text = soup.get_text()
    lines = [re.sub(r"[ \t ​]+", " ", ln).strip() for ln in text.splitlines()]
    out: list[str] = []
    for ln in lines:
        if not ln:
            if out and out[-1] != "":
                out.append("")
            continue
        if out and out[-1] == "•":
            out[-1] = "• " + ln
        else:
            out.append(ln)
    return "\n".join(out).strip()


_NORM_RULES = [
    (r"front[\s-]?end", "frontend"), (r"back[\s-]?end", "backend"), (r"full[\s-]?stack", "fullstack"),
    (r"\bui\s*/\s*ux\b", "ui ux"), (r"\bux\s*/\s*ui\b", "ui ux"), (r"\bsqa\b", "qa"),
    (r"quality\s+assurance", "qa"), (r"programme", "program"), (r"centre", "center"),
    (r"\bm\s*&\s*e\b", "monitoring evaluation"), (r"monitoring\s*(?:and|&)\s*evaluation", "monitoring evaluation"),
    (r"\bsr\.?(?=\s)", "senior"), (r"\bjr\.?(?=\s)", "junior"), (r"node\.?js", "nodejs"), (r"react\.?js", "react"),
    (r"vue\.?js", "vue"), (r"\.net\b", "dotnet"), (r"c#", "csharp"), (r"c\+\+", "cpp"),
    (r"e-?commerce", "ecommerce"), (r"wordpress", "wordpress"), (r"customer\s+care", "customer service"),
]
_NORM_COMPILED = [(re.compile(p, re.I), r) for p, r in _NORM_RULES]


def norm(s: str) -> str:
    s = (s or "").lower()
    for p, r in _NORM_COMPILED:
        s = p.sub(r, s)
    return s


_TOKEN = re.compile(r"[a-z0-9]+")


def tokens(s: str) -> list[str]:
    return _TOKEN.findall(norm(s))


def word_in(phrase_norm: str, text_norm: str) -> bool:
    """Whole-word match; a plural ending is allowed ("test case" matches "test cases")."""
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase_norm) + r"(?:s|es)?(?![a-z0-9])", text_norm) is not None


def host_of(url: str) -> str:
    return urlparse(url).netloc.lower()
