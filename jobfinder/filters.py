"""Decide which jobs to keep: location rules, freshness, relevance to the CV."""
from __future__ import annotations

import re
from datetime import timedelta

from . import vocab
from .models import Job
from .util import find_deadline, norm, now_utc, tokens, word_in

_BD = [norm(p) for p in vocab.BD_PLACES]
_OPEN = [norm(p) for p in vocab.OPEN_REGIONS]
_RESTRICT = [norm(p) for p in vocab.RESTRICTIVE_PHRASES]
_PUNCT = re.compile(r"[()\-/,|:;.%!]")
_GENERIC_WORDS = re.compile(
    r"\b(remote|fully|100|work|from|home|wfh|job|position|role|only|based|location|flexible|na|n a|tbd|any|ok)\b", re.I)


def _strip_generic(nloc: str) -> str:
    return _GENERIC_WORDS.sub(" ", _PUNCT.sub(" ", nloc)).strip()


def _has_bd(text: str) -> bool:
    t = norm(text)
    return any(word_in(p, t) for p in _BD)


def classify_location(job: Job, include_unclear: bool, remote_anywhere: bool = False) -> str | None:
    """Return a reject reason, or None (and fill job.where / job.where_kind) if the job is allowed.

    remote_anywhere=True keeps remote jobs aimed at other countries too, labelled with the limit
    the employer stated, so you can decide whether to apply.
    """
    reason = _classify(job, include_unclear)
    if reason and remote_anywhere and job.remote:
        if "not in allowed countries" in reason:
            detail = f"employer lists: {job.location}"
        else:
            detail = reason.removeprefix("remote, ").removeprefix("but ")
        job.where, job.where_kind = f"Remote - {detail}", "remote_other"
        return None
    return reason


def _classify(job: Job, include_unclear: bool) -> str | None:
    loc = job.location or ""
    regions = [r.lower() for r in job.regions]
    desc = norm(job.description[:6000])

    if not job.remote:
        if _has_bd(loc):
            job.where, job.where_kind = f"Office - {loc}", "bangladesh"
            return None
        return "on-site/hybrid outside Bangladesh"

    # remote job from here on
    clash = title_region_clash(job)
    if clash:
        return clash
    if regions:
        if "bangladesh" in regions:
            job.where, job.where_kind = "Remote - Bangladesh eligible", "remote"
            return None
        return "remote, but Bangladesh not in allowed countries"
    if job.timezones and not any(abs(float(t) - 6) <= 0.5 for t in job.timezones):
        return "remote, but timezone excludes Bangladesh (UTC+6)"
    if _has_bd(loc):
        job.where, job.where_kind = f"Remote - {loc}", "remote"
        return None

    nloc = norm(loc)
    restricted = next((p for p in _RESTRICT if word_in(p, desc)), None)
    if any(word_in(p, nloc) for p in _OPEN):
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

def title_region_clash(job: Job) -> str | None:
    """A remote job titled e.g. 'Engineer (USA)' or '[EU] ...' is for that region only."""
    if job.regions and "bangladesh" in [r.lower() for r in job.regions]:
        return None  # the source explicitly says Bangladesh is allowed
    m = next((x for x in _REGION_IN_TITLE.finditer(job.title) if x.group(0) != "us" and x.group(0) != "Us"), None)
    if m and not re.search(r"\b(asia|apac|global|worldwide|anywhere|bangladesh)\b", job.title, re.I):
        return f"remote, but title says '{m.group(0)}'"
    return None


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
