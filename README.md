# Chakri Dao (চাকরি দাও)

A free web app: people sign in with Google, upload their CV, and get a private list of **live** jobs that match it.

- **Each user picks their country** in Preferences (default: Bangladesh; 36 countries are supported, listed in `REGIONS` in `chakridao/vocab.py`).
- **Remote jobs from anywhere in the world.** Jobs that clearly accept the user's country (worldwide, an area that includes it such as Asia, Europe or the Americas, or the country itself listed) come first. Jobs where the employer prefers other regions are still listed, tagged, so the user decides.
- **Office or hybrid jobs only if they are in the user's country.**
- **Remove jobs you don't want.** The × next to a job moves it to the Removed tab, and it never shows up in a search again. Restore it from that tab any time. The ✓ does the same for jobs you applied to (the Applied tab).
- Expired posts are removed: posted too long ago, deadline passed, listing end date passed, or the post page says closed/removed.
- Every job has its full description, a job post link and an application link.
- It never applies for anyone. The only email it sends is to the user themselves when their automatic search is done.

## How it works for a user

1. **Sign in with Google.** The first sign-in creates the account. No password to remember.
2. **Upload a CV** (PDF, DOCX or TXT, up to 3 MB) on **My CV**. The job titles and skills read from it appear as tags. Remove the wrong ones and add missing ones; those edits are saved to the account.
3. **Find jobs.** Results are ranked by match score. Click a job to see the full description and the Apply button. The browser Back button and the in-app "← Back" both return to the list at the same scroll position.
4. **Update the CV any time** with "Replace CV". Every search reads the latest CV again, so changes are always included. The job list shows a notice when the CV or preferences changed since it was made.
5. **Log out** ends the session on the server. Pressing Back afterwards shows the sign-in page, not the private pages.

## How user data is protected

Every API request first passes through the security middleware (`chakridao/middleware.py`):

- **Sign-in guard:** every route except `config`, `auth` and `me` needs a valid session. The user is identified **only from the session cookie** (`HttpOnly`, `Secure`, `SameSite=Lax`, `__Host-` prefix), never from anything the browser sends, so one user can't reach another user's data.
- **Signed session tokens:** forged or edited cookies are rejected before any database lookup. Sessions last 7 days, and logout deletes them on the server straight away.
- **CSRF protection:** requests that change data need the app's own `X-CD` header, a matching `Origin`, a same-origin `Sec-Fetch-Site`, and a JSON body.
- **No CORS:** other websites can't call the API.
- **Limits:** a per-IP rate limit for all routes, kept generous because mobile carriers share IPs. Per-account limits for sign-in, uploads, searches and page checks. A 4.4 MB request-size cap.
- **Hardened responses:** security headers (CSP, HSTS, no framing, no sniffing), and API answers are never cached.
- **No leaks:** errors never show stack traces. Logs carry only a request id, the route, the status, the time and a hashed IP (no emails or tokens).
- **Encryption at rest:** CVs, preferences, job lists and sessions are encrypted (Fernet/AES) with a key derived from `APP_SECRET`.
- **Safe page checks:** the live check only opens job posts from the user's own list.
- **Account deletion ends every session:** sessions are indexed per user, so "Delete my account" signs out all devices.

## Admin area (owner only)

`/admin` shows a table of every user (email, name, joined, last login, current CV, number of CV versions, last search) and a page per user where each CV version can be downloaded. Code: `chakridao/admin.py`.

- **Only `atiqrony.aiub@gmail.com`** (the `ADMIN_EMAILS` set in `admin.py`) can open it, and only after a **verified Google sign-in**. The local dev sign-in counts only on a local dev server.
- The check runs **on the server for every admin request**. Hiding the link in the menu is only cosmetic. Everyone else gets a plain `404`.
- The admin session must be **less than 12 hours old**, otherwise log out and sign in again.
- Every list, view and download is written to an **encrypted audit log** (shown at the bottom of `/admin`).
- The admin never sees a user's own JSearch API key.
- Users are listed from the `users:index` set. Accounts created before it existed are added automatically the first time `/admin` opens.

## CV backups

Every CV a user uploads is kept as an encrypted version in their account. It's their personal backup history (`u:<user>:cvversions` plus one `u:<user>:cvv:<n>` entry per file).

- **Replace CV** adds a new version. Uploading the same file again reuses the stored copy.
- **Remove** only stops using the current CV. Every version stays and can be restored from **My CV → CV history**.
- Any version can be downloaded or made the current CV again.
- Up to 100 versions per user.
- CVs uploaded before versioning existed are moved into the history automatically.
- Only **Delete my account** removes the history, and only when the user asks for it.

## Project layout

| Path | What it is |
|---|---|
| `public/` | The front end: `index.html`, `app.js` (pages and routing), `app.css` |
| `api/index.py` | The Vercel entrypoint: one Python function serving every `/api/...` route |
| `chakridao/wsgi.py` | The WSGI app behind it (routes the API, can also serve the pages) |
| `chakridao/middleware.py` | Security middleware: sign-in guard, CSRF, rate limits, headers, logging |
| `chakridao/web.py` | All API logic: sign-in, CV + backups, preferences, jobs |
| `chakridao/store.py` | Storage: Upstash Redis on Vercel, a local JSON file in development |
| `chakridao/security.py` | Encryption, session tokens, user ids |
| `chakridao/` (rest) | The job-search engine: CV reading, sources, filters, live check |
| `vercel.json` | Function time limits, page routing, security headers |
| `dev_server.py` | Runs the same app locally |

## Deploy to Vercel

You need three things: a **Google OAuth client** (for sign-in), an **Upstash Redis** database (for user data), and an **APP_SECRET**.

### 1. Create the Google sign-in client

1. Open https://console.cloud.google.com → create a project (e.g. "Chakri Dao").
2. **APIs & Services → OAuth consent screen**: choose **External**, fill in the app name and your email, and save. Publish the app when you're ready for everyone to use it; while it is in "Testing", only the test users you add can sign in.
3. **APIs & Services → Credentials → Create credentials → OAuth client ID** → type **Web application**.
4. Under **Authorized JavaScript origins** add:
   - `http://localhost:8000` (local testing)
   - `https://<your-project>.vercel.app` (and any custom domain)
5. Copy the **Client ID** (it ends in `.apps.googleusercontent.com`).

### 2. Create the Vercel project

1. Push this folder to GitHub, then on https://vercel.com → **Add New… → Project** → import the repository. Framework preset: **Other**; leave the build settings empty (`vercel.json` already sets everything; if the dashboard shows a Python preset, switch it to **Other**).
2. In the project, open **Storage → Marketplace → Upstash for Redis** → create a free database and **connect it to this project**. This adds `KV_REST_API_URL` and `KV_REST_API_TOKEN` automatically.
3. Under **Settings → Environment Variables** add:

| Variable | Value |
|---|---|
| `GOOGLE_CLIENT_ID` | The Client ID from step 1 |
| `APP_SECRET` | A long random string (at least 32 characters). Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. **Keep it safe and never change it**: it encrypts all user data, and changing it makes existing data unreadable. |
| `JSEARCH_API_KEY` | *Optional.* RapidAPI key for JSearch (adds LinkedIn, Indeed, bdjobs…), shared by all users |
| `JSEARCH_REQUESTS_PER_SEARCH` | *Optional.* JSearch calls per search with the shared key (default 4) |
| `RELIEFWEB_APPNAME` | *Optional.* Adds UN / NGO jobs |
| `CRON_SECRET` | *Needed for automatic searches.* A random string of at least 16 characters (generate it like `APP_SECRET`). Vercel Cron sends it automatically. |
| `RESEND_API_KEY` + `MAIL_FROM` | *For the "search is done" email (option 1).* A Resend API key, and a sender on a domain you verified there, e.g. `Chakri Dao <jobs@yourdomain.com>`. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | *For the email (option 2).* Any SMTP account. Gmail: host `smtp.gmail.com`, port `587`, your Gmail address and a Google **app password** (about 500 emails a day). Optional `MAIL_FROM`. |
| `APP_URL` | *Optional.* Site link used in emails (default: the Vercel production address). |
| `ALLOWED_HOSTS` | *Optional.* Comma-separated host names the API answers for, e.g. `chakri-dao.vercel.app,chakridao.com`. Other hosts are refused. |

4. **Deploy** (or **Redeploy** after adding variables). Then add the final `https://…vercel.app` address to the Google client's Authorized JavaScript origins if you haven't already.

**Recommended:** in **Firewall**, add a rate-limit rule for `/api/*` (for example 60 requests per minute per IP). The app also has its own per-user limits.

## Search modes, the daily limit and emails

- **Once a day:** every user can run one search per day, manual or automatic, counted together. The day resets at midnight in the user's own time zone. After a search, the button shows when the next one is allowed. The admin account is exempt, for testing.
- **Preferences → Search mode:**
  - **Manual:** the user clicks "Find new jobs".
  - **Automatic:** every day, every 2 days, every 3 days, every week or every 2 weeks, at an hour the user picks in their own time zone.
- **Email:** when an automatic search finishes, the user gets an email at their Google address with the number of matches, the top 5 titles and a link to the site. It never contains CV data. Users can turn it off. Set up Resend *or* SMTP (see the variables above). Without either, searches still run, but no email is sent.
- If the user already searched that day, the automatic run counts that search and moves on to its next time (no second search, no email).

### Running the automatic searches

- `vercel.json` adds a Vercel Cron job that calls `/api/cron` once a day (03:00 UTC = 9:00 in Bangladesh). Set `CRON_SECRET`, otherwise `/api/cron` answers 404.
- **Exact hours:** the free Hobby plan allows only one cron run per day. To honour every user's chosen hour, also call the endpoint every hour from a free scheduler such as cron-job.org:
  - URL `https://<your-app>.vercel.app/api/cron`, method GET
  - header `Authorization: Bearer <CRON_SECRET>`

  (On Vercel Pro, change the schedule in `vercel.json` to `0 * * * *` instead.)
- Each call runs up to `CRON_BATCH` (default 3) due searches in parallel within the 60-second limit. With many users, call it more often (for example every 10 minutes).
- A missed run happens as soon as the user opens their job list. A failed search is retried an hour later. Users without a CV are skipped until their next time.

## Run the web app locally

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python dev_server.py
```

Open http://localhost:8000. Data is saved in `.localdata/` (git-ignored). Without `GOOGLE_CLIENT_ID`, a local-only **Dev sign-in** (any email) is shown so you can test; it never works on Vercel. To test real Google sign-in locally:

```
set GOOGLE_CLIENT_ID=xxxx.apps.googleusercontent.com
.venv\Scripts\python dev_server.py
```

## Command-line version (for one person, on your own PC)

The original desktop tool still works and writes HTML / Excel / CSV reports to `output/`:

1. Put your CV in a `cv` folder (the newest PDF / DOCX / TXT is used).
2. Optionally copy `keys.example.toml` to `keys.toml` and add your keys.
3. Double-click **`run.bat`**, or run `python -m chakridao --open`.

Settings are in `config.toml` (`extra_titles`, `exclude_titles`, `exclude_title_words`, `max_age_days`, `remote_anywhere`, …). Run `python -m chakridao --profile-only` to see what is read from your CV without searching.

To search automatically every day at 9:00:

```
schtasks /Create /SC DAILY /ST 09:00 /TN "Chakri Dao" /TR "\"<full path to>\run_scheduled.bat\""
```

## Sources

| Source | Covers | Needs a key? |
|---|---|---|
| Himalayas | Remote jobs, including a filter for jobs open to the user's country | No |
| Remotive, Remote OK, Jobicy, We Work Remotely, Working Nomads | Remote jobs worldwide | No |
| JSearch (Google for Jobs) | LinkedIn, Indeed, Glassdoor, bdjobs, company career pages (office jobs in the user's country + remote) | Free RapidAPI key |
| ReliefWeb | UN / NGO / development jobs | Free approved appname |

bdjobs.com and skill.jobs forbid automated access in their robots.txt, so they are not scraped directly. Their listings arrive through JSearch, because Google for Jobs indexes them.

## Good to know

- **"Active in … feed"**: some sites block automated page checks. Their feeds only list active jobs, so these jobs are kept and labelled with the feed they are still listed in.
- **We Work Remotely** only shows the employer's apply link to signed-in users.
- **"Remote · verify region"**: the post doesn't say which countries it accepts. Read the description before applying.
