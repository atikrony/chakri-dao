from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass
class Job:
    source: str
    title: str
    company: str
    post_url: str
    apply_url: str = ""
    location: str = ""              # where the candidate may work from (as the source states it)
    regions: list[str] = field(default_factory=list)      # explicit allowed countries, if the source gives them
    timezones: list[float] = field(default_factory=list)  # explicit allowed UTC offsets, if given
    remote: bool | None = None
    posted_at: datetime | None = None
    expires_at: datetime | None = None
    description: str = ""
    salary: str = ""
    job_type: str = ""
    hq: str = ""                    # office/HQ location shown for info only
    # filled in by the pipeline
    where: str = ""                 # human label: "Remote - Bangladesh eligible", "Office - Dhaka"...
    where_kind: str = ""            # "remote" | "remote_unclear" | "remote_other" | "local" (office in the
                                    # user's country; lists saved before regions say "bangladesh")
    deadline: date | None = None
    score: int = 0
    matched_titles: list[str] = field(default_factory=list)
    matched_skills: list[str] = field(default_factory=list)
    live: str = ""                  # "live" | "unverified: ..." | "not checked"
    is_new: bool = False
    also_on: list[str] = field(default_factory=list)

    def key(self) -> str:
        import re
        t = re.sub(r"[^a-z0-9]+", " ", self.title.lower()).strip()
        c = re.sub(r"[^a-z0-9]+", " ", self.company.lower()).strip()
        c = re.sub(r"\b(inc|llc|ltd|limited|gmbh|co|corp|corporation|plc|pvt|private)\b", "", c).strip()
        return f"{t}|{c}"

    def to_dict(self) -> dict:
        """JSON-friendly version for the web app."""
        return {
            "key": self.key(), "source": self.source, "also_on": self.also_on, "title": self.title,
            "company": self.company, "post_url": self.post_url, "apply_url": self.apply_url or self.post_url,
            "where": self.where, "where_kind": self.where_kind,
            "posted_at": self.posted_at.isoformat() if self.posted_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "salary": self.salary, "job_type": self.job_type, "hq": self.hq if self.hq != self.location else "",
            "score": self.score, "matched": self.matched_titles + self.matched_skills,
            "description": self.description[:20000], "live": self.live,
        }
