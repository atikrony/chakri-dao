"""Decide which jobs to keep: location rules, freshness, relevance to the CV."""
from __future__ import annotations

import re
from datetime import timedelta

from . import vocab
from .models import Job
from .util import find_deadline, norm, now_utc, tokens, word_in

_PUNCT = re.compile(r"[()\-/,|:;.%!]")
_GENERIC_WORDS = re.compile(
    r"\b(remote|fully|100|work|from|home|wfh|job|position|role|only|based|location|flexible|na|n a|tbd|any|ok)\b", re.I)


def _strip_generic(nloc: str) -> str:
    return _GENERIC_WORDS.sub(" ", _PUNCT.sub(" ", nloc)).strip()


def _utc_label(o: float) -> str:
    """6 -> 'UTC+6', 5.5 -> 'UTC+5:30', -3.5 -> 'UTC-3:30'."""
    sign = "-" if o < 0 else "+"
    h, m = divmod(round(abs(o) * 60), 60)
    return f"UTC{sign}{h}" + (f":{m:02d}" if m else "")


def _tz_words(offsets) -> list[str]:
    """Ways a location field can name the country's time zones: 'gmt+6', 'utc +5:30'..."""
    out = []
    for o in offsets:
        num = _utc_label(o)[3:]
        if num in ("+0", "-0"):
            num = "+0"
        for p in ("gmt", "utc"):
            out += [p + num, f"{p} {num}"]
    return out


class Region:
    """Location rules for the user's home country (see vocab.REGIONS)."""

    def __init__(self, code=None):
        r = vocab.region(code)
        self.code, self.name, self.utc = r["code"], r["name"], r["utc"]
        self.names = [r["name"].lower(), *r["aliases"]]
        self.zones = list(r["zones"])
        # everything that means "this country or an area that includes it"
        self.member = {*self.names, *self.zones, r["code"].lower()}
        self.places = [norm(p) for p in vocab.REGION_PLACES.get(self.code, self.names)]
        self.open = [norm(p) for p in vocab.GLOBAL_OPEN + self.zones + _tz_words(self.utc)]
        self.restrict = [norm(p) for zone, phrases in vocab.RESTRICTIVE_BY_ZONE.items()
                         if zone not in self.member for p in phrases]
        self.utc_text = " / ".join(_utc_label(o) for o in self.utc)
        # words in a title that show the job is open to this country after all: "(USA, Asia)", "[Global]"
        long_words = [w for w in ["global", "worldwide", "anywhere", *self.names, *self.zones] if len(w) > 2]
        short = [w.upper() for w in self.names if len(w) <= 2]  # "US", "UK": only in capitals, not "us"
        self.title_ok = re.compile(
            "|".join([r"\b(?i:" + "|".join(re.escape(w) for w in long_words) + r")\b"] +
                     [r"\b" + re.escape(w) + r"\b" for w in short]))
        # other countries and narrower areas this country is NOT in: blanked out before matching, so the
        # zone "africa" doesn't match "South Africa" for Nigeria, nor "asia" match "East Asia" for Bangladesh
        foreign = {p for p in vocab.AREA_QUALIFIERS + [o["name"].lower() for o in vocab.REGIONS.values()]
                   if p not in self.member}
        self.foreign = re.compile(r"(?<![a-z0-9])(?:" + "|".join(
            re.escape(norm(p)) for p in sorted(foreign, key=len, reverse=True)) + r")(?![a-z0-9])")

    def local_view(self, nloc: str) -> str:
        """A normalised location with other countries and areas removed."""
        return self.foreign.sub(" ", nloc)

    def has_place(self, text: str) -> bool:
        t = self.local_view(norm(text))
        return any(word_in(p, t) for p in self.places)

    def tz_ok(self, offsets) -> bool:
        return any(abs(float(t) - o) <= 0.5 for t in offsets for o in self.utc)


_REGIONS: dict[str, Region] = {}


def get_region(code=None) -> Region:
    code = vocab.region(code)["code"]
    if code not in _REGIONS:
        _REGIONS[code] = Region(code)
    return _REGIONS[code]


def classify_location(job: Job, include_unclear: bool, remote_anywhere: bool = False,
                      region: str | None = None) -> str | None:
    """Return a reject reason, or None (and fill job.where / job.where_kind) if the job is allowed.

    region is the user's home country code (default Bangladesh). remote_anywhere=True keeps remote
    jobs aimed at other countries too, labelled with the limit the employer stated, so the user can
    decide whether to apply.
    """
    reason = _classify(job, include_unclear, get_region(region))
    if reason and remote_anywhere and job.remote:
        if "not in allowed countries" in reason:
            detail = f"employer lists: {job.location}"
        else:
            detail = reason.removeprefix("remote, ").removeprefix("but ")
        job.where, job.where_kind = f"Remote - {detail}", "remote_other"
        return None
    return reason


def _classify(job: Job, include_unclear: bool, rg: Region) -> str | None:
    loc = job.location or ""
    regions = [r.lower() for r in job.regions]
    desc = norm(job.description[:6000])

    if not job.remote:
        if rg.has_place(loc):
            job.where, job.where_kind = f"Office - {loc}", "local"
            return None
        return f"on-site/hybrid outside {rg.name}"

    # remote job from here on
    clash = title_region_clash(job, rg)
    if clash:
        return clash
    if regions:
        if any(n in regions for n in rg.names):
            job.where, job.where_kind = f"Remote - {rg.name} eligible", "remote"
            return None
        return f"remote, but {rg.name} not in allowed countries"
    if job.timezones and not rg.tz_ok(job.timezones):
        return f"remote, but timezone excludes {rg.name} ({rg.utc_text})"
    if rg.has_place(loc):
        job.where, job.where_kind = f"Remote - {loc}", "remote"
        return None
    if not _strip_generic(norm(loc)) and _title_names_home(job, rg):
        job.where, job.where_kind = f"Remote - {rg.name} (from the job title)", "remote"
        return None

    nloc = norm(loc)
    restricted = next((p for p in rg.restrict if word_in(p, desc)), None)
    if any(word_in(p, rg.local_view(nloc)) for p in rg.open):
        if restricted:
            return f"remote, but description says '{restricted}'"
        job.where, job.where_kind = f"Remote - {loc}", "remote"
        return None
    if _strip_generic(nloc):
        return f"remote, restricted to: {loc[:60]}"
    if restricted:
        return f"remote, but description says '{restricted}'"
    if not include_unclear:
        return "remote, region not stated"
    job.where, job.where_kind = "Remote - region not stated (verify)", "remote_unclear"
    return None


def check_fresh(job: Job, max_age_days: int) -> str | None:
    now = now_utc()
    if job.expires_at and job.expires_at < now:
        return "expired (listing end date passed)"
    if job.posted_at and job.posted_at < now - timedelta(days=max_age_days):
        return f"older than {max_age_days} days"
    if job.posted_at and job.posted_at > now + timedelta(days=2):
        job.posted_at = None  # bogus future date
    dl = find_deadline(job.description)
    if dl:
        job.deadline = dl
        if dl < now.date():
            return "expired (application deadline passed)"
    elif job.expires_at:
        job.deadline = job.expires_at.date()
    return None


# ------------------------------------------------------------------ relevance
_SENIORITY = {"senior", "junior", "lead", "principal", "staff", "head", "chief", "mid", "entry", "level", "i", "ii",
              "iii", "iv", "remote", "hybrid", "contract", "freelance", "part", "time", "full", "the", "and", "of",
              "for", "a", "an", "to", "in", "with", "at", "intern", "internship", "trainee", "temporary", "job"}
# role nouns: a job can still match if only these differ ("Customer Support Specialist" ~ "... Representative")
_ROLE_NOUNS = {"engineer", "specialist", "representative", "executive", "officer", "assistant", "associate",
               "manager", "analyst", "agent", "coordinator", "consultant", "expert", "professional", "member",
               "worker", "operator", "clerk", "administrator", "advisor", "adviser", "partner", "generalist"}
# a single one of these words is too vague to call a match on its own
_BROAD = {"software", "data", "customer", "sales", "marketing", "research", "project", "program", "content",
          "business", "account", "product", "operation", "office", "it", "technical", "digital", "web", "quality",
          "service", "support", "client", "finance", "financial", "hr", "human", "resource", "field", "design",
          "social", "media", "admin", "general", "system", "development", "communication", "mobile", "cloud"}
_TECH = {"solution", "software", "cloud", "enterprise", "data", "salesforce", "security", "technical", "platform",
         "system", "network", "aws", "azure", "integration", "it", "application", "infrastructure", "devops", "ai",
         "ml", "backend", "frontend", "fullstack", "api", "database", "sap", "oracle", "servicenow", "java"}
_STEM = {"tester": "test", "testing": "test", "supporter": "support", "engineering": "engineer"}


def _stem(w: str) -> str:
    w = _STEM.get(w, w)
    if len(w) > 4 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    return w


def _title_tokens(t: str) -> set[str]:
    return {_stem(w) for w in tokens(t) if w not in _SENIORITY}


_REGION_IN_TITLE = re.compile(
    r"\b(usa|u\.s\.|united states|uk|united kingdom|eu|europe|european|emea|americas|north america|latam|"
    r"latin america|canada|australia|new zealand|germany|france|spain|italy|netherlands|poland|portugal|ireland|"
    r"india|philippines|brazil|mexico|colombia|argentina|japan|singapore|dach|nordics)\b|\bUS\b", re.I)

def _title_region_words(job: Job) -> list[str]:
    return [x.group(0) for x in _REGION_IN_TITLE.finditer(job.title) if x.group(0) not in ("us", "Us")]  # "join us"


def _title_names_home(job: Job, rg: Region, words: list[str] | None = None) -> bool:
    words = _title_region_words(job) if words is None else words
    mine = [w for w in words if vocab.TITLE_REGION_WORDS.get(w.lower(), w.lower()) in rg.member]
    if not mine:
        return False
    title = rg.local_view(job.title.lower())  # "New Mexico" is not Mexico
    return any(re.search(r"(?<![a-z0-9])" + re.escape(w.lower()) + r"(?![a-z0-9])", title) for w in mine)


def title_region_clash(job: Job, rg: Region | None = None) -> str | None:
    """A remote job titled e.g. 'Engineer (USA)' or '[EU] ...' is for that region only –
    unless that region is (or includes) the user's own country."""
    rg = rg or get_region()
    if job.regions and any(n in [r.lower() for r in job.regions] for n in rg.names):
        return None  # the source explicitly says the user's country is allowed
    words = _title_region_words(job)
    if not words:
        return None
    if _title_names_home(job, rg, words):
        return None  # the title names the user's own country or an area that includes it
    if rg.title_ok.search(job.title):
        return None
    return f"remote, but title says '{words[0]}'"


class Scorer:
    def __init__(self, profile, extra_exclude_words: list[str]):
        self.titles = []
        for t in profile.match_titles:
            toks = _title_tokens(t)
            if toks:
                distinct = toks - _ROLE_NOUNS
                if len(distinct) == 1 and next(iter(distinct)) in _BROAD:
                    distinct = set()  # too vague to match on its own
                self.titles.append((t, toks, distinct))
        self.skills = [(s, norm(s)) for s in profile.skills]
        self.exclude = [norm(w) for w in extra_exclude_words if w.strip()]

    def excluded(self, job: Job) -> str | None:
        nt = norm(job.title)
        for w in self.exclude:
            if word_in(w, nt):
                return f"title contains excluded word '{w}'"
        return None

    def score(self, job: Job) -> int:
        jt = _title_tokens(job.title)
        best, matched = 0.0, []
        for t, toks, distinct in self.titles:
            if toks == {"architect"} and jt & _TECH:
                continue  # "Solutions Architect" is IT, not buildings
            ov = len(toks & jt) / len(toks)
            strength = ov if ov >= 0.66 else (0.8 if distinct and distinct <= jt else 0.0)
            if strength:
                best = max(best, strength)
                matched.append(t)
        text = norm(job.title + "\n" + job.description)
        skills = [s for s, ns in self.skills if word_in(ns, text)]
        job.matched_titles = matched[:4]
        job.matched_skills = skills[:12]
        skill_part = min(len(skills), 6) / 6
        return round(100 * (0.65 * best + 0.35 * skill_part))
