"""Write the results: an HTML page to browse, plus CSV and Excel copies."""
from __future__ import annotations

import csv
import html
from datetime import datetime
from pathlib import Path

from . import vocab
from .models import Job
from .util import safe_url

COLUMNS = ["Score", "New", "Title", "Company", "Where", "Posted", "Deadline", "Live check", "Source",
           "Job post link", "Application link", "Salary", "Type", "Matched", "Description"]


def _row(j: Job) -> list:
    return [
        j.score, "NEW" if j.is_new else "", j.title, j.company, j.where,
        j.posted_at.strftime("%Y-%m-%d") if j.posted_at else "",
        j.deadline.isoformat() if j.deadline else "", j.live, ", ".join([j.source] + j.also_on),
        j.post_url, j.apply_url or j.post_url, j.salary, j.job_type,
        ", ".join(j.matched_titles + j.matched_skills), j.description,
    ]


def write_csv(jobs: list[Job], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for j in jobs:
            w.writerow(_row(j))


def write_xlsx(jobs: list[Job], path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Jobs"
    ws.append(COLUMNS)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E79")
    for j in jobs:
        row = _row(j)
        row[-1] = row[-1][:32000]  # Excel cell limit
        row = [ILLEGAL(v) if isinstance(v, str) else v for v in row]
        ws.append(row)
        r = ws.max_row
        for col in (10, 11):
            cell = ws.cell(row=r, column=col)
            if cell.value:
                cell.hyperlink = cell.value
                cell.font = Font(color="0563C1", underline="single")
    widths = [7, 6, 42, 26, 34, 11, 11, 22, 20, 40, 40, 18, 14, 40, 80]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(path)


def ILLEGAL(s: str) -> str:
    # openpyxl refuses control characters
    return "".join(ch for ch in s if ch in "\t\n\r" or ord(ch) >= 32)


# ------------------------------------------------------------------ HTML
CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2330;--mute:#5d6678;--line:#e3e6ec;--acc:#1f5fbf;--ok:#1c7c4a;--warn:#a15c00;--new:#c2185b}
@media (prefers-color-scheme:dark){:root{--bg:#14171c;--card:#1c2027;--ink:#e6e9ef;--mute:#9aa3b2;--line:#2c323c;--acc:#6ea8ff;--ok:#5cc58f;--warn:#e0a040;--new:#ff6fa5}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.wrap{max-width:1040px;margin:0 auto;padding:28px 18px 60px}
h1{font-size:24px;margin:0 0 4px}.sub{color:var(--mute);margin:0 0 18px}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin-bottom:16px}
.panel h2{font-size:14px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute);margin:0 0 8px}
.chips span{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:1px 10px;margin:2px 4px 2px 0;font-size:13px}
.stats{display:flex;flex-wrap:wrap;gap:22px}.stats b{font-size:22px;display:block}
.stats div{color:var(--mute);font-size:13px}
table.mini{border-collapse:collapse;font-size:13px;width:100%}table.mini td{padding:3px 8px 3px 0;border-bottom:1px solid var(--line)}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;position:sticky;top:0;background:var(--bg);padding:10px 0;z-index:2}
.bar input[type=search]{flex:1;min-width:220px;padding:9px 12px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font-size:15px}
.bar label{font-size:13px;color:var(--mute);white-space:nowrap}
.job{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin:10px 0}
.job h3{margin:0;font-size:17px}.job h3 a{color:var(--ink);text-decoration:none}.job h3 a:hover{text-decoration:underline}
.meta{color:var(--mute);font-size:13px;margin:4px 0 8px;display:flex;flex-wrap:wrap;gap:4px 14px}
.tag{font-size:12px;font-weight:600;border-radius:6px;padding:1px 7px;margin-left:6px;vertical-align:middle}
.t-new{color:#fff;background:var(--new)}.t-bd{color:#fff;background:var(--ok)}.t-rm{color:var(--acc);border:1px solid var(--acc)}
.t-uc{color:var(--warn);border:1px solid var(--warn)}.t-ot{color:var(--mute);border:1px solid var(--mute)}
.score{float:right;font-weight:700;font-size:18px;color:var(--acc)}.score small{display:block;font-size:11px;font-weight:400;color:var(--mute);text-align:right}
.btns a{display:inline-block;margin:4px 8px 4px 0;padding:6px 12px;border-radius:8px;text-decoration:none;font-size:14px;font-weight:600}
.b1{background:var(--acc);color:#fff}.b2{border:1px solid var(--acc);color:var(--acc)}
.matched{font-size:12.5px;color:var(--mute);margin-top:4px}
details{margin-top:8px}summary{cursor:pointer;color:var(--acc);font-size:14px}
.desc{white-space:pre-wrap;font-size:14px;border-top:1px solid var(--line);margin-top:8px;padding-top:8px;max-height:none}
.live-u{color:var(--warn)}.live-ok{color:var(--ok)}
.empty{padding:30px;text-align:center;color:var(--mute)}
footer{color:var(--mute);font-size:12.5px;margin-top:28px}
"""

JS = """
const q=document.getElementById('q'),cb=[...document.querySelectorAll('.bar input[type=checkbox]')];
function apply(){const s=q.value.toLowerCase().trim();const f=Object.fromEntries(cb.map(c=>[c.id,c.checked]));let n=0;
document.querySelectorAll('.job').forEach(el=>{const k=el.dataset.kind;let ok=(!s||el.textContent.toLowerCase().includes(s))
&&(k!=='local'||f.fbd)&&(k!=='remote'||f.frm)&&(k!=='remote_unclear'||f.fuc)&&(k!=='remote_other'||f.fot)
&&(!f.fnew||el.dataset.new==='1');
el.style.display=ok?'':'none';if(ok)n++});document.getElementById('cnt').textContent=n+' shown';}
q.addEventListener('input',apply);cb.forEach(c=>c.addEventListener('change',apply));apply();
"""


def _e(s) -> str:
    return html.escape(str(s or ""), quote=True)


def _card(j: Job, home: str) -> str:
    post = safe_url(j.post_url)
    apply = safe_url(j.apply_url) or post
    kind = "local" if j.where_kind == "bangladesh" else j.where_kind
    tag = {"local": f'<span class="tag t-bd">{_e(home)} office</span>',
           "remote": '<span class="tag t-rm">Remote</span>',
           "remote_unclear": '<span class="tag t-uc">Remote · verify region</span>',
           "remote_other": '<span class="tag t-ot">Remote · employer prefers other regions</span>'}.get(kind, "")
    new = '<span class="tag t-new">NEW</span>' if j.is_new else ""
    meta = [f"<b>{_e(j.company) or 'Company not stated'}</b>", _e(j.where)]
    if j.posted_at:
        meta.append("Posted " + j.posted_at.strftime("%d %b %Y"))
    if j.deadline:
        meta.append("Deadline " + j.deadline.strftime("%d %b %Y"))
    if j.salary:
        meta.append(_e(j.salary))
    if j.job_type:
        meta.append(_e(j.job_type))
    if j.hq and j.hq != j.location:
        meta.append("Employer location: " + _e(j.hq))
    src = ", ".join([j.source] + j.also_on)
    live_cls = "live-ok" if j.live == "live" else "live-u"
    live_txt = ("Post page checked: live" if j.live == "live" else
                "Not re-checked (live check turned off)" if j.live == "not checked" else
                j.live[0].upper() + j.live[1:])
    meta.append(f'<span class="{live_cls}">{_e(live_txt)}</span>')
    btns = ""
    if post:
        btns += f'<a class="b2" href="{_e(post)}" target="_blank" rel="noopener noreferrer">Job post ↗</a>'
    if apply:
        lbl = "Apply ↗" if apply != post else "Apply (on the post page) ↗"
        btns += f'<a class="b1" href="{_e(apply)}" target="_blank" rel="noopener noreferrer">{lbl}</a>'
    matched = ", ".join(j.matched_titles + j.matched_skills)
    return f"""
<article class="job" data-kind="{_e(kind)}" data-new="{1 if j.is_new else 0}">
  <div class="score">{j.score}<small>match</small></div>
  <h3><a href="{_e(post)}" target="_blank" rel="noopener noreferrer">{_e(j.title)}</a>{new}{tag}</h3>
  <div class="meta">{''.join(f'<span>{m}</span>' for m in meta)}</div>
  <div class="btns">{btns}</div>
  {f'<div class="matched">Matches your CV: {_e(matched)}</div>' if matched else ''}
  <div class="matched">Source: {_e(src)}</div>
  <details><summary>Full job description</summary><div class="desc">{_e(j.description) or 'No description provided by the source – open the job post.'}</div></details>
</article>"""


def write_html(jobs: list[Job], path: Path, *, profile, stats: dict, source_status: dict, dropped: dict,
               cfg: dict) -> None:
    now = datetime.now()
    home = vocab.region(cfg.get("location", {}).get("region"))["name"]
    n_bd = sum(j.where_kind in ("local", "bangladesh") for j in jobs)
    n_rm = sum(j.where_kind == "remote" for j in jobs)
    n_uc = sum(j.where_kind == "remote_unclear" for j in jobs)
    n_ot = sum(j.where_kind == "remote_other" for j in jobs)
    n_new = sum(j.is_new for j in jobs)
    anywhere = bool(cfg.get("location", {}).get("remote_anywhere", False))
    scope = (f"remote jobs from anywhere in the world, or office jobs in {home}" if anywhere else
             f"remote jobs open to {home}, or office jobs in {home}")
    src_rows = "".join(f"<tr><td>{_e(k)}</td><td>{_e(v)}</td></tr>" for k, v in source_status.items())
    drop_rows = "".join(f"<tr><td>{_e(k)}</td><td>{v}</td></tr>"
                        for k, v in sorted(dropped.items(), key=lambda kv: -kv[1]))
    cards = "".join(_card(j, home) for j in jobs) or '<div class="empty">No matching live jobs this run.</div>'
    chips = lambda xs: "".join(f"<span>{_e(x)}</span>" for x in xs)  # noqa: E731
    age = cfg.get("freshness", {}).get("max_age_days", 30)
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Chakri Dao – {now:%d %b %Y}</title>
<style>{CSS}</style></head><body><div class="wrap">
<h1>Chakri Dao – job matches for your CV</h1>
<p class="sub">Run {now:%d %b %Y, %H:%M} · {scope} · posted in the last {age} days · expired posts removed</p>

<div class="panel"><div class="stats">
  <div><b>{len(jobs)}</b>jobs listed</div><div><b>{n_new}</b>new since last run</div>
  <div><b>{n_rm}</b>remote ({_e(home)} OK)</div><div><b>{n_uc}</b>remote, region not stated</div>
  <div><b>{n_ot}</b>remote, employer prefers other regions</div>
  <div><b>{n_bd}</b>{_e(home)} office</div><div><b>{stats.get('collected', 0)}</b>jobs scanned</div>
</div></div>

<div class="panel"><h2>What I read from your CV</h2>
  <div style="font-size:13px;color:var(--mute)">{_e(profile.cv_file)}</div>
  <p style="margin:8px 0 4px"><b>Searched titles:</b></p><div class="chips">{chips(profile.search_titles)}</div>
  <p style="margin:8px 0 4px"><b>Also matched against:</b></p><div class="chips">{chips(profile.match_titles[len(profile.search_titles):]) or '<span>–</span>'}</div>
  <p style="margin:8px 0 4px"><b>Skills used for scoring:</b></p><div class="chips">{chips(profile.skills) or '<span>–</span>'}</div>
  <p style="font-size:13px;color:var(--mute)">Wrong or missing titles? Edit <code>extra_titles</code> / <code>exclude_titles</code> in config.toml.</p>
</div>

<div class="panel"><details><summary>Sources and why jobs were left out</summary>
  <table class="mini" style="margin-top:8px">{src_rows}</table>
  <table class="mini" style="margin-top:12px">{drop_rows}</table></details></div>

<div class="bar"><input id="q" type="search" placeholder="Filter by word: company, skill, city…">
  <label><input type="checkbox" id="frm" checked> Remote</label>
  <label><input type="checkbox" id="fuc" checked> Region not stated</label>
  <label><input type="checkbox" id="fot" checked> Other regions</label>
  <label><input type="checkbox" id="fbd" checked> {_e(home)} office</label>
  <label><input type="checkbox" id="fnew"> New only</label>
  <label id="cnt"></label></div>
{cards}
<footer>Jobs from Himalayas, Remotive, Remote OK, Jobicy, We Work Remotely, Working Nomads and (when keys are set)
JSearch / ReliefWeb. Each job links back to its original source. Nothing was applied for or emailed automatically.</footer>
</div><script>{JS}</script></body></html>"""
    path.write_text(doc, encoding="utf-8")
