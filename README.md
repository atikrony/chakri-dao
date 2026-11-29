# Job Finder

Reads your CV, searches job sites, and gives you a report of **live** jobs that match it:

- **Remote jobs from anywhere in the world.** Jobs that clearly accept Bangladesh (worldwide / Asia / Bangladesh listed) come first. Jobs where the employer prefers other regions (e.g. "US only") are still listed, tagged with that limit, so you decide whether to apply. Turn this off with `remote_anywhere = false` in `config.toml`.
- **Office or hybrid jobs only if they are in Bangladesh.**
- Expired posts are removed (posted > 30 days ago, deadline passed, listing end date passed, or the post page says closed/removed).
- Every job has its **full description**, a **job post link** and an **application link**.
- It never applies or sends email for you.

## Quick start

1. Put your CV (PDF, DOCX or TXT) in the `cv` folder. If there are several, the newest one is used.
2. Double-click **`run.bat`**. The report opens in your browser when it finishes (about 1–3 minutes).

Results are saved in `output/`:

| File | What it is |
|---|---|
| `latest.html` | The newest report: search box, filters, full descriptions, Job post / Apply buttons |
| `jobs_<date>.xlsx` / `.csv` | The same jobs as a spreadsheet, with clickable links |
| `left_out_last_run.csv` | Every job that was dropped and why, so you can check the rules |

Jobs you haven't seen in an earlier run are marked **NEW**.

## Sources

| Source | Covers | Needs an account? |
|---|---|---|
| Himalayas | Remote jobs (only those open to Bangladesh) | No |
| Remotive, Remote OK, Jobicy, We Work Remotely, Working Nomads | Remote jobs worldwide | No |
| **JSearch (Google for Jobs)** | LinkedIn, Indeed, Glassdoor, bdjobs, company career pages; Bangladesh office jobs plus more remote jobs | **Free RapidAPI key** |
| ReliefWeb | UN / NGO / development jobs in Bangladesh and home-based roles | Free approved "appname" |

bdjobs.com and skill.jobs forbid automated access in their robots.txt, so they are not scraped directly. Their listings reach you through JSearch, because Google for Jobs indexes them.

### Adding JSearch (recommended: the biggest boost)

1. Create a free account at https://rapidapi.com
2. Open the **JSearch** API (by OpenWeb Ninja / letscrape) and subscribe to the **Basic (free)** plan.
3. Copy your `X-RapidAPI-Key` into `keys.toml` → `jsearch_api_key = "..."`.

The tool limits itself to the monthly quota set in `config.toml` (default 200 requests, 8 per run).

### Adding ReliefWeb (only useful for NGO / development / UN careers)

Request an appname at https://apidoc.reliefweb.int/parameters#appname, then put it in `keys.toml` → `reliefweb_appname = "..."`.

## Adjusting the search (`config.toml`)

- `extra_titles`: job titles to search in addition to those found in your CV.
- `exclude_titles`: titles found in your CV that you don't want.
- `exclude_title_words`: e.g. `["Senior", "Lead", "Director"]` to skip senior roles.
- `max_age_days`: how recent a job must be (default 30).
- `include_unclear_region`: show remote jobs that don't state which countries they accept (tagged "verify region").

To see what the tool reads from your CV without searching:
`.venv\Scripts\python -m jobfinder --profile-only`

## Run it automatically every day

Run this once in a Command Prompt to search daily at 9:00:

```
schtasks /Create /SC DAILY /ST 09:00 /TN "Job Finder" /TR "\"e:\job\run_scheduled.bat\""
```

Open `output\latest.html` whenever you want to see the newest results. To stop the daily run:
`schtasks /Delete /TN "Job Finder" /F`

## Good to know

- **"Active in … feed (page check not possible)"**: Himalayas and Jobicy block automated page checks. Their feeds only list active jobs, and Himalayas gives an end date, so these jobs are kept and labelled honestly.
- **We Work Remotely** only shows the employer's apply link to signed-in users. For WWR jobs, open the post and sign in with a free account to apply.
- **"Remote – region not stated (verify)"**: the post doesn't say which countries it accepts. Read the description before applying.
- Remotive asks API users to fetch at most ~4 times a day, so don't run the tool more often than that.
