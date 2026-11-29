"""Job Finder – run with:  python -m jobfinder   (or double-click run.bat)"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tomllib
import webbrowser
from collections import Counter
from datetime import datetime
from pathlib import Path

from . import sources
from .cv_reader import build_profile, find_cv
from .filters import Scorer, check_fresh, classify_location
from .liveness import check_live
from .models import Job
from .report import write_csv, write_html, write_xlsx

ROOT = Path(__file__).resolve().parent.parent


def load_toml(path: Path) -> dict:
    if not path.is_file():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def _bucket(reason: str) -> str:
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


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="Find remote / Bangladesh jobs that match your CV.")
    ap.add_argument("--cv", help="path to a CV file (default: newest file in the cv folder)")
    ap.add_argument("--no-live-check", action="store_true", help="skip opening each job page (faster, less sure)")
    ap.add_argument("--max-age", type=int, help="only jobs posted within this many days")
    ap.add_argument("--open", action="store_true", help="open the report in your browser when done")
    ap.add_argument("--profile-only", action="store_true", help="just show what was read from the CV")
    args = ap.parse_args()

    cfg = load_toml(ROOT / "config.toml")
    keys = load_toml(ROOT / "keys.toml")
    if args.max_age:
        cfg.setdefault("freshness", {})["max_age_days"] = args.max_age
    fresh = cfg.get("freshness", {})
    max_age = int(fresh.get("max_age_days", 30))
    srcs = cfg.get("sources", {})

    # ---- 1. CV
    cv_cfg = cfg.get("cv", {})
    cv = find_cv(ROOT / cv_cfg.get("folder", "cv"), args.cv or cv_cfg.get("file", ""))
    if not cv:
        print(f"No CV found. Put your CV (PDF, DOCX or TXT) in: {ROOT / cv_cfg.get('folder', 'cv')}")
        return 1
    profile = build_profile(cv, cfg)
    print(f"CV: {cv.name}  ({profile.word_count} words)")
    if profile.word_count < 30:
        print("  ! Very little text could be read. If the CV is a scanned image, export it as a text PDF or DOCX.")
    print("  Titles from CV     :", ", ".join(profile.from_cv_titles) or "-")
    print("  Titles from skills :", ", ".join(profile.inferred_titles) or "-")
    print("  Searching for      :", ", ".join(profile.search_titles) or "-")
    print("  Skills for scoring :", ", ".join(profile.skills) or "-")
    if not profile.search_titles:
        print("No job titles could be worked out. Add some to extra_titles in config.toml.")
        return 1
    if args.profile_only:
        return 0

    # ---- 2. collect
    jsearch_key = os.environ.get("JSEARCH_API_KEY") or keys.get("jsearch_api_key", "")
    rw_app = os.environ.get("RELIEFWEB_APPNAME") or keys.get("reliefweb_appname", "")
    plan = [
        ("Himalayas", "himalayas", lambda: sources.himalayas(profile, cfg)),
        ("Remotive", "remotive", lambda: sources.remotive(profile, cfg)),
        ("Remote OK", "remoteok", lambda: sources.remoteok(profile, cfg)),
        ("Jobicy", "jobicy", lambda: sources.jobicy(profile, cfg)),
        ("We Work Remotely", "weworkremotely", lambda: sources.weworkremotely(profile, cfg)),
        ("Working Nomads", "workingnomads", lambda: sources.workingnomads(profile, cfg)),
        ("JSearch (Google for Jobs)", "jsearch",
         (lambda: sources.jsearch(profile, cfg, jsearch_key, ROOT / "data" / "jsearch_usage.json"))
         if jsearch_key else None),
        ("ReliefWeb (UN/NGO)", "reliefweb", (lambda: sources.reliefweb(profile, cfg, rw_app)) if rw_app else None),
    ]
    print("\nCollecting jobs…")
    raw: list[Job] = []
    status: dict[str, str] = {}
    for name, key, fn in plan:
        if not srcs.get(key, True):
            status[name] = "turned off in config.toml"
            continue
        if fn is None:
            status[name] = "skipped – no API key in keys.toml"
            print(f"  {name:<28} skipped (no key)")
            continue
        try:
            got = fn()
            raw += got
            status[name] = f"{len(got)} jobs fetched"
            print(f"  {name:<28} {len(got):>4} jobs")
        except Exception as e:
            status[name] = f"failed: {e}"
            print(f"  {name:<28} FAILED: {e}")

    # ---- 3. de-duplicate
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
    jobs = list(merged.values())

    # ---- 4. filter
    dropped: Counter = Counter()
    scorer = Scorer(profile, cfg.get("search", {}).get("exclude_title_words", []))
    min_score = int(cfg.get("search", {}).get("min_score", 30))
    include_unclear = bool(cfg.get("location", {}).get("include_unclear_region", True))
    remote_anywhere = bool(cfg.get("location", {}).get("remote_anywhere", False))
    kept: list[Job] = []
    debug_rows = []
    for j in jobs:
        reason = (scorer.excluded(j) or classify_location(j, include_unclear, remote_anywhere)
                  or check_fresh(j, max_age))
        if not reason:
            j.score = scorer.score(j)
            if j.score < min_score:
                reason = "not relevant to the CV"
        if reason:
            dropped[_bucket(reason)] += 1
            debug_rows.append((j.source, j.title, j.company, j.location, reason, j.post_url))
        else:
            kept.append(j)
    print(f"\n{len(jobs)} unique jobs scanned, {len(kept)} pass location / freshness / relevance rules.")

    # ---- 5. live check
    if fresh.get("check_live", True) and not args.no_live_check and kept:
        print("Checking each job post is still live…")
        check_live(kept, log=print)
        still = []
        for j in kept:
            if j.live.startswith("expired"):
                dropped["post page shows expired / removed"] += 1
                debug_rows.append((j.source, j.title, j.company, j.location, j.live, j.post_url))
            else:
                still.append(j)
        kept = still
    else:
        for j in kept:
            j.live = "not checked"

    # ---- 6. new vs seen, sort
    seen_file = ROOT / "data" / "seen.json"
    try:
        seen = json.loads(seen_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    today = datetime.now().strftime("%Y-%m-%d")
    for j in kept:
        k = j.key()
        j.is_new = k not in seen
        seen.setdefault(k, today)
    seen_file.parent.mkdir(exist_ok=True)
    seen_file.write_text(json.dumps(seen, indent=0), encoding="utf-8")

    # jobs that clearly accept Bangladesh first, then the rest; best match first within each group
    kind_rank = {"remote": 0, "bangladesh": 0, "remote_unclear": 1, "remote_other": 1}
    kept.sort(key=lambda j: (kind_rank.get(j.where_kind, 2), -j.score,
                             -(j.posted_at.timestamp() if j.posted_at else 0)))

    # ---- 7. write
    out = ROOT / "output"
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    html_path = out / f"jobs_{stamp}.html"
    write_html(kept, html_path, profile=profile, stats={"collected": len(jobs)}, source_status=status,
               dropped=dict(dropped), cfg=cfg)
    shutil.copyfile(html_path, out / "latest.html")
    write_csv(kept, out / f"jobs_{stamp}.csv")
    try:
        write_xlsx(kept, out / f"jobs_{stamp}.xlsx")
    except Exception as e:
        print(f"(Excel file not written: {e})")
    import csv
    with (out / "left_out_last_run.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Source", "Title", "Company", "Location", "Why left out", "Link"])
        w.writerows(debug_rows)

    n_new = sum(j.is_new for j in kept)
    print(f"\nDone: {len(kept)} jobs ({n_new} new).")
    print("Why others were left out:")
    for k, v in dropped.most_common():
        print(f"  {v:>5}  {k}")
    print(f"\nReport : {html_path}")
    print(f"Excel  : {out / f'jobs_{stamp}.xlsx'}")
    print(f"Latest : {out / 'latest.html'}")
    if args.open:
        webbrowser.open(html_path.as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
