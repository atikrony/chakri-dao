"""Read the CV and turn it into search titles + skills."""
from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from . import vocab
from .util import norm, word_in

CV_EXTS = {".pdf", ".docx", ".txt", ".md"}


@dataclass
class Profile:
    cv_file: str
    search_titles: list[str]          # titles used as search queries (capped)
    match_titles: list[str]           # all titles used for relevance scoring
    skills: list[str]
    from_cv_titles: list[str] = field(default_factory=list)
    inferred_titles: list[str] = field(default_factory=list)
    word_count: int = 0


def find_cv(folder: Path, explicit: str = "") -> Path | None:
    if explicit:
        p = Path(explicit)
        return p if p.is_file() else None
    if not folder.is_dir():
        return None
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in CV_EXTS
             and not p.name.startswith(("~$", "."))]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


MAX_UNZIPPED = 30_000_000  # guard against zip bombs in uploaded .docx files


def read_bytes(data: bytes, ext: str) -> str:
    """Extract plain text from a CV file's bytes (.pdf, .docx, .txt, .md)."""
    ext = ext.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:30])
    if ext == ".docx":
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_UNZIPPED:
                raise ValueError("the Word file is too large to read")
            root = ET.fromstring(z.read(info))
        paras = []
        for p in root.iter(ns + "p"):
            paras.append("".join(t.text or "" for t in p.iter(ns + "t")))
        return "\n".join(paras)
    if ext in (".txt", ".md"):
        return data.decode("utf-8", errors="replace")
    raise ValueError("unsupported file type – use PDF, DOCX or TXT")


def read_text(path: Path) -> str:
    return read_bytes(path.read_bytes(), path.suffix)


_SKIP_SECTIONS = {"reference", "references", "personal information", "personal details"}


def _heading_key(line: str) -> str:
    return re.sub(r"[^a-z ]", "", line.lower()).strip()


def _strip_sections(text: str) -> str:
    """Drop sections that describe other people (references) or personal data, not your skills."""
    out, skipping = [], False
    for line in text.splitlines():
        key = _heading_key(line)
        if key in vocab.HEADINGS:
            skipping = key in _SKIP_SECTIONS
        if not skipping:
            out.append(line)
    return "\n".join(out)


def _skills_section(text: str) -> list[str]:
    """Pull short items out of a 'Skills'-type section of the CV."""
    items: list[str] = []
    in_skills = False
    for raw in text.splitlines():
        line = raw.strip()
        key = _heading_key(line)
        if key in vocab.HEADINGS:
            in_skills = "skill" in key or key in {"tools", "core competencies"}
            continue
        if not in_skills or not line:
            continue
        for part in re.split(r"[,•|;·●▪■•:]|\s-\s|\(|\)", line):
            part = re.sub(r"^[\s\-–*:]+|[\s\-–*:.]+$", "", part)
            low = part.lower()
            if 2 <= len(part) <= 40 and len(part.split()) <= 4 and low not in vocab.SOFT_SKILLS \
                    and low not in vocab.SKILL_NOISE and not re.search(r"\d{4}|@|http", part):
                items.append(part)
    return items


def build_profile(cv_path: Path, cfg: dict) -> Profile:
    return build_profile_from_text(read_text(cv_path), cfg, str(cv_path))


def build_profile_from_text(full_text: str, cfg: dict, cv_name: str = "") -> Profile:
    text = _strip_sections(full_text)
    ntext = norm(text)
    s = cfg.get("search", {})

    # 1) titles literally written in the CV, ranked by how often / how early they appear
    found = []
    for t in vocab.TITLES:
        nt = norm(t)
        hits = [m.start() for m in re.finditer(r"(?<![a-z0-9])" + re.escape(nt) + r"(?![a-z0-9])", ntext)]
        if hits:
            found.append((t, len(hits), hits[0]))
    # drop a title if it only appears inside a longer found title ("architect" inside "landscape architect")
    names = [f[0] for f in found]
    found = [f for f in found if not any(
        o != f[0] and word_in(norm(f[0]), norm(o)) and
        len(re.findall(r"(?<![a-z0-9])" + re.escape(norm(o)) + r"(?![a-z0-9])", ntext)) >= f[1]
        for o in names)]
    found.sort(key=lambda f: (-f[1], f[2]))
    from_cv = [f[0].title().replace("Ui Ux", "UI/UX").replace("Qa ", "QA ").replace("It ", "IT ")
               .replace("Hr ", "HR ").replace("Seo ", "SEO ").replace("3D", "3D") for f in found]

    # 2) titles implied by the tools/skills in the CV
    fam_scores = []
    for fam, (signals, titles) in vocab.FAMILIES.items():
        hit = {sg for sg in signals if word_in(norm(sg), ntext)}
        if len(hit) >= 2:
            fam_scores.append((len(hit), titles))
    fam_scores.sort(key=lambda x: -x[0])
    inferred = [t for _, ts in fam_scores for t in ts]

    def dedup(seq):
        seen, out = set(), []
        for x in seq:
            k = norm(x).strip()
            if k and k not in seen:
                seen.add(k)
                out.append(x)
        return out

    excl = {norm(x) for x in s.get("exclude_titles", [])}
    all_titles = [t for t in dedup(list(s.get("extra_titles", [])) + from_cv + inferred) if norm(t) not in excl]
    max_titles = int(s.get("max_titles", 6))

    # skills: known vocabulary found in the CV + the CV's own skills section + user extras
    skills = []
    for sg in [x for fam in vocab.FAMILIES.values() for x in fam[0]] + vocab.SKILLS:
        if word_in(norm(sg), ntext):
            skills.append(sg)
    skills += _skills_section(text)
    skills += list(s.get("extra_keywords", []))
    generic = {"research", "community", "english", "bangla", "word", "presentation", "documentation",
               "sales", "climate", "survey", "typing", "stakeholder", "workshop", "construction", "git", "r"}
    skills = [k for k in dedup(skills) if norm(k) not in generic]

    return Profile(
        cv_file=cv_name,
        search_titles=all_titles[:max_titles],
        match_titles=all_titles,
        skills=skills,
        from_cv_titles=from_cv,
        inferred_titles=[t for t in dedup(inferred) if t not in from_cv and norm(t) not in excl],
        word_count=len(full_text.split()),
    )
