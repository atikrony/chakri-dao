# Chakri Khuji (চাকরি খুঁজি)

A free web app: people sign in with Google, upload their CV, and get a private list of **live** jobs that match it.

- **Remote jobs from anywhere in the world.** Jobs that clearly accept Bangladesh (worldwide / Asia / Bangladesh listed) come first. Jobs where the employer prefers other regions are still listed, tagged, so the user decides.
- **Office or hybrid jobs only if they are in Bangladesh.**
- Expired posts are removed: posted too long ago, deadline passed, listing end date passed, or the post page says closed/removed.
- Every job has its full description, a job post link and an application link.
- It never applies or sends email for anyone.

## How it works for a user

1. **Sign in with Google.** The first sign-in creates the account. No password to remember.
2. **Upload a CV** (PDF, DOCX or TXT, up to 3 MB) on **My CV**. The job titles and skills read from it appear as tags. Remove the wrong ones and add missing ones; those edits are saved to the account.
3. **Find jobs.** Results are ranked by match score. Click a job to see the full description and the Apply button. The browser Back button and the in-app "← Back" both return to the list at the same scroll position.
4. **Update the CV any time** with "Replace CV". Every search reads the latest CV again, so changes are always included. The job list shows a notice when the CV or preferences changed since it was made.
5. **Log out** ends the session on the server. Pressing Back afterwards shows the sign-in page, not the private pages.

## How user data is protected

- Each user is identified **only from their session cookie** (`HttpOnly`, `Secure`, `SameSite=Lax`), never from anything the browser sends. No endpoint accepts a user id, so one user can't ask for another user's CV or jobs.
- CVs, preferences, job lists and sessions are **encrypted** (Fernet / AES) with a key derived from `APP_SECRET` before they are stored. Even someone with database access can't read them without that secret.
- Sessions last 7 days. Logout deletes the session from the database straight away, so a copied cookie stops working.
- Requests that change data must come from the app itself (custom header + Origin check), which blocks cross-site request forgery.
- The live check only opens job posts from the user's own job list, never arbitrary URLs.
- Users can download or remove their CV, and delete their whole account and data from **Preferences**.

## Project layout

| Path | What it is |
|---|---|
| `public/` | The front end: `index.html`, `app.js` (pages and routing), `app.css` |
| `api/index.py` | The Vercel entrypoint: one Python function serving every `/api/...` route |
| `chakrikhuji/wsgi.py` | The WSGI app behind it (routes the API, can also serve the pages) |
| `chakrikhuji/web.py` | All API logic: sign-in, sessions, CV, preferences, jobs |
| `chakrikhuji/store.py` | Storage: Upstash Redis on Vercel, a local JSON file in development |
| `chakrikhuji/security.py` | Encryption, session tokens, user ids |
| `chakrikhuji/` (rest) | The job-search engine: CV reading, sources, filters, live check |
| `vercel.json` | Function time limits, page routing, security headers |
| `dev_server.py` | Runs the same app locally |

## Deploy to Vercel

You need three things: a **Google OAuth client** (for sign-in), an **Upstash Redis** database (for user data), and an **APP_SECRET**.

### 1. Create the Google sign-in client

1. Open https://console.cloud.google.com → create a project (e.g. "Chakri Khuji").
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

4. **Deploy** (or **Redeploy** after adding variables). Then add the final `https://…vercel.app` address to the Google client's Authorized JavaScript origins if you haven't already.

**Recommended:** in **Firewall**, add a rate-limit rule for `/api/*` (for example 60 requests per minute per IP). The app also has its own per-user limits.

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
3. Double-click **`run.bat`**, or run `python -m chakrikhuji --open`.

Settings are in `config.toml` (`extra_titles`, `exclude_titles`, `exclude_title_words`, `max_age_days`, `remote_anywhere`, …). Run `python -m chakrikhuji --profile-only` to see what is read from your CV without searching.

To search automatically every day at 9:00:

```
schtasks /Create /SC DAILY /ST 09:00 /TN "Chakri Khuji" /TR "\"<full path to>\run_scheduled.bat\""
```

## Sources

| Source | Covers | Needs a key? |
|---|---|---|
| Himalayas | Remote jobs, including a Bangladesh-eligible filter | No |
| Remotive, Remote OK, Jobicy, We Work Remotely, Working Nomads | Remote jobs worldwide | No |
| JSearch (Google for Jobs) | LinkedIn, Indeed, Glassdoor, bdjobs, company career pages | Free RapidAPI key |
| ReliefWeb | UN / NGO / development jobs | Free approved appname |

bdjobs.com and skill.jobs forbid automated access in their robots.txt, so they are not scraped directly. Their listings arrive through JSearch, because Google for Jobs indexes them.

## Good to know

- **"Active in … feed (page check not possible)"**: some sites block automated page checks. Their feeds only list active jobs, so these jobs are kept and labelled honestly.
- **We Work Remotely** only shows the employer's apply link to signed-in users.
- **"Remote · verify region"**: the post doesn't say which countries it accepts. Read the description before applying.
