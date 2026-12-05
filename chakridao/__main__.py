"""Chakri Dao (command line) – run with:  python -m chakridao   (or double-click run.bat)

The web version lives in api/ and public/ (see README.md).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
import tomllib
import webbrowser
from datetime import datetime
from pathlib import Path

from .cv_reader import build_profile, find_cv
from .liveness import check_live
from .pipeline import collect, dedupe, filter_jobs, sort_jobs
from .report import write_csv, write_html, write_xlsx

ROOT = Path(__file__).resolve().parent.parent


def load_toml(path: Path) -> dict:
    if not path.is_file():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="Chakri Dao: find remote jobs and local office jobs (your region in config.toml) that match your CV.")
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

    # ---- 2. collect, de-duplicate, filter
    jsearch_key = os.environ.get("JSEARCH_API_KEY") or keys.get("jsearch_api_key", "")
    rw_app = os.environ.get("RELIEFWEB_APPNAME") or keys.get("reliefweb_appname", "")
    print("\nCollecting jobs…")
    raw, status = collect(profile, cfg, jsearch_key=jsearch_key, reliefweb_app=rw_app,
                          jsearch_usage=ROOT / "data" / "jsearch_usage.json", log=print)
    jobs = dedupe(raw)
    kept, dropped, debug_rows = filter_jobs(jobs, profile, cfg)
    print(f"\n{len(jobs)} unique jobs scanned, {len(kept)} pass location / freshness / relevance rules.")

    # ---- 3. live check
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

    # ---- 4. new vs seen, sort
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
    sort_jobs(kept)

    # ---- 5. write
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
