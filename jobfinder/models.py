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
    where: str = ""                 # human label: "Remote - open to Bangladesh", "Office - Dhaka"...
    where_kind: str = ""            # "remote" | "remote_unclear" | "bangladesh"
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
