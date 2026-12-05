/* Chakri Dao – single-page app. Pages: / (sign in), /jobs, /jobs/<id>, /applied, /removed, /cv, /preferences */
(() => {
"use strict";

// ------------------------------------------------------------------ helpers
const $ = id => document.getElementById(id);
const main = $("view");
// Pages are built into a detached element and swapped in all at once (no blank frame = no flicker).
let view = main;

/** h("div", {class: "x", onclick: fn}, child, "text", ...) – builds DOM safely (text is never parsed as HTML). */
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c instanceof Node ? c : String(c));
  return e;
}
const safeUrl = u => (typeof u === "string" && /^https?:\/\//i.test(u)) ? u : "";
const fmtDate = s => { if (!s) return ""; const d = new Date(s); return isNaN(d) ? "" : d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }); };
function ago(s) {
  const sec = Math.max(0, (Date.now() - new Date(s)) / 1000);
  if (sec < 60) return "just now";
  const m = Math.round(sec / 60); if (m < 60) return m + (m === 1 ? " minute ago" : " minutes ago");
  const hr = Math.round(m / 60); if (hr < 24) return hr + (hr === 1 ? " hour ago" : " hours ago");
  const d = Math.round(hr / 24); return d + (d === 1 ? " day ago" : " days ago");
}
const fmtWhen = s => { const d = new Date(s); if (isNaN(d)) return "";
  const day = d.toDateString() === new Date().toDateString() ? "today" : d.toDateString() === new Date(Date.now() + 864e5).toDateString() ? "tomorrow" : fmtDate(s);
  return `${day} at ${d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`; };
const kb = n => n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";

let toastTimer;
function toast(text) {
  const t = $("toast"); t.textContent = text; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 3500);
}
const msgBox = (text, kind = "err") => text ? h("div", { class: "msg " + kind, role: kind === "err" ? "alert" : null, text }) : null;

// theme follows the system; nothing to toggle

// ------------------------------------------------------------------ state (in memory only – cleared on logout)
let me;            // undefined = not loaded yet, null = signed out, object = signed in
let cfg = null;    // /api/config
let jobsData;      // /api/jobs response
let cvData;        // /api/cv response
let prefs;         // /api/prefs response
let applied;       // /api/applied response
let removedJobs;   // /api/removed response
const NEW_FILTER = () => ({ q: "", kind: "all", sort: "score", limit: 30 });
let listFilter = NEW_FILTER();
let searching = false, liveGen = 0;
let flash = "";    // message to show on the next page

function clearState() {
  me = null; jobsData = cvData = prefs = applied = removedJobs = undefined; liveGen++; searching = false;
  listFilter = NEW_FILTER();
}

// ------------------------------------------------------------------ theme: Auto (follows the system) → Light → Dark
const THEMES = { auto: "◐ Auto", light: "☀ Light", dark: "☾ Dark" };
function currentTheme() { const t = document.documentElement.dataset.theme; return t === "light" || t === "dark" ? t : "auto"; }
function showTheme() {
  const t = currentTheme();
  $("themebtn").textContent = THEMES[t];
  $("themebtn").setAttribute("aria-label", `Theme: ${t}. Click to change.`);
  $("themebtn").title = "Change theme (Auto follows your device)";
}
$("themebtn").addEventListener("click", () => {
  const order = ["auto", "light", "dark"];
  const t = order[(order.indexOf(currentTheme()) + 1) % 3];
  if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
  try { t === "auto" ? localStorage.removeItem("cd-theme") : localStorage.setItem("cd-theme", t); } catch {}
  showTheme();
});
showTheme();

// ------------------------------------------------------------------ API
class HttpError extends Error { constructor(status, message) { super(message); this.status = status; } }

async function api(path, { method = "GET", body } = {}) {
  const opts = { method, credentials: "same-origin", headers: {} };
  if (method !== "GET") opts.headers["X-CD"] = "1";
  if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  let r;
  try { r = await fetch("/api/" + path, opts); }
  catch { throw new HttpError(0, "Could not reach the server. Check your internet connection and try again."); }
  let data = {};
  try { data = await r.json(); } catch {}
  if (r.status === 401 && path !== "auth" && path !== "me") {
    const wasIn = !!me; clearState();
    if (wasIn) flash = "Your session has ended. Please sign in again.";
    go("/", { replace: true });
    throw new HttpError(401, data.error || "Please sign in.");
  }
  if (!r.ok) throw new HttpError(r.status, data.error || (r.status === 504 ? "That took too long. Please try again." : `Request failed (${r.status}).`));
  return data;
}

// ------------------------------------------------------------------ router (real URLs, so the browser Back button works)
history.scrollRestoration = "manual";
const scrolls = {};
let idx = (history.state && history.state.idx) || 0;
if (!history.state) history.replaceState({ idx: 0 }, "");

function go(path, { replace = false } = {}) {
  scrolls[idx] = scrollY;
  if (replace) history.replaceState({ idx }, "", path);
  else { idx += 1; history.pushState({ idx }, "", path); }
  render(true);
}
/** In-app Back button: previous page if there is one inside the app, else a sensible parent page. */
function back(fallback) {
  if (idx > 0) history.back(); else go(fallback, { replace: true });
}
addEventListener("popstate", e => { scrolls[idx] = scrollY; idx = (e.state && e.state.idx) || 0; render(false, true); });
// a page restored from the back/forward cache is re-checked with the server (without a full reload flash)
addEventListener("pageshow", e => { if (e.persisted) { clearState(); me = undefined; render(false); } });
document.addEventListener("click", e => {
  const a = e.target.closest("a[data-link]");
  if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault(); go(a.getAttribute("href"));
});

let renderSeq = 0, booted = false;
/** isNew: a new page (scroll to top). fromPop: browser Back/Forward (restore that page's scroll).
 *  Otherwise the same page is refreshed after an action, so the scroll position stays where it is. */
async function render(isNew, fromPop = false) {
  const seq = ++renderSeq;
  const keepY = scrollY;
  const path = location.pathname.replace(/\/+$/, "") || "/";
  if (me === undefined) {
    try { const d = await api("me"); me = d.user ? d : null; }
    catch (e) {
      if (e.status !== 401) { me = undefined; return showFatal(e.message); }
      me = null;
    }
    if (seq !== renderSeq) return;
  }
  updateHeader(path);
  let page;
  if (path === "/") {
    if (me) return go(me.has_cv ? "/jobs" : "/cv", { replace: true });
    page = pageWelcome;
  } else if (!me) {
    flash = flash || "Please sign in to continue.";
    return go("/", { replace: true });
  } else if (path === "/jobs") page = pageJobs;
  else if (path === "/applied") page = pageApplied;
  else if (path === "/removed") page = pageRemoved;
  else if (/^\/jobs\/[a-f0-9]{12}$/.test(path)) page = seq => pageJob(path.slice(6), seq);
  else if (path === "/cv") page = pageCv;
  else if (path === "/preferences") page = pagePrefs;
  else if (path === "/admin" && me.is_admin) page = pageAdmin;
  else if (/^\/admin\/[a-f0-9]{32}$/.test(path) && me.is_admin) page = seq => pageAdminUser(path.slice(7), seq);
  else page = pageNotFound;
  const next = document.createElement("div");
  view = next;  // the page builds here, off screen, while the old page stays visible
  try { await page(seq); } catch (e) { if (e.status !== 401 && seq === renderSeq) { next.textContent = ""; next.append(msgBox(e.message)); } }
  if (seq !== renderSeq) return;  // a newer render took over; it owns `view` now
  view = main;
  main.replaceChildren(...next.childNodes);
  scrollTo(0, isNew ? 0 : fromPop ? (scrolls[idx] || 0) : keepY);
  // move keyboard focus to the new page's content – but not on the very first load,
  // so the first Tab still reaches "Skip to content"
  if (isNew && booted) view.focus({ preventScroll: true });
  booted = true;
}
const stale = seq => seq !== renderSeq;

function updateHeader(path) {
  const inApp = !!me;
  $("nav").hidden = $("user").hidden = !inApp;
  $("nav-admin").hidden = !(inApp && me.is_admin);  // cosmetic only: the server checks every admin request
  document.querySelector(".brand").setAttribute("href", inApp ? "/jobs" : "/");
  for (const a of $("nav").querySelectorAll("a")) {
    const href = a.getAttribute("href");
    const on = path === href || ((href === "/jobs" || href === "/admin") && path.startsWith(href + "/")) || (href === "/jobs" && (path === "/applied" || path === "/removed"));
    on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  }
  if (inApp) {
    $("email").textContent = me.user.email;
    const pic = safeUrl(me.user.picture);
    $("avatar").hidden = !pic; if (pic) $("avatar").src = pic;
  }
  const titles = { "/": "Sign in", "/jobs": "Jobs for you", "/cv": "My CV", "/preferences": "Preferences", "/admin": "Users", "/applied": "Applied jobs", "/removed": "Removed jobs" };
  document.title = (titles[path] || (path.startsWith("/jobs/") ? "Job details" : path.startsWith("/admin/") ? "User" : "Chakri Dao")) + " · Chakri Dao";
}

function showFatal(text) {
  view = main;
  main.textContent = "";
  main.append(h("div", { class: "card empty" }, h("h2", { text: "Something went wrong" }), h("p", { class: "muted", text }),
    h("button", { class: "btn", type: "button", onclick: () => location.reload() }, "Try again")));
}

const backBtn = (label, fallback) => h("button", { class: "back", type: "button", onclick: () => back(fallback) }, "← ", label);
function takeFlash(kind = "info") { const f = flash; flash = ""; return msgBox(f, kind); }

// ------------------------------------------------------------------ logout
$("logout").addEventListener("click", async () => {
  $("logout").disabled = true;
  try { await api("auth", { method: "POST", body: { action: "logout" } }); } catch {}
  try { window.google && google.accounts && google.accounts.id.disableAutoSelect(); } catch {}
  clearState();
  // replace() so this page is not kept in history; the private pages are re-checked if visited again
  location.replace("/");
});

// ------------------------------------------------------------------ page: welcome / sign in
async function pageWelcome(seq) {
  if (!cfg) cfg = await api("config");
  if (stale(seq)) return;
  const signin = h("div", { class: "signin", id: "gbtn" });
  const err = h("div");
  view.append(
    takeFlash("warn") || "",
    h("section", { class: "hero" },
      h("h1", { text: "Upload your CV once. Get live jobs that match it." }),
      h("p", { text: "Remote jobs from around the world and office jobs in your country, ranked by how well they fit your CV. Expired posts are removed automatically." })),
    signin, err,
    h("p", { class: "small muted", style: "text-align:center" }, "Your CV and job lists are stored encrypted and are visible only to you and the site administrator. We never apply or email anyone on your behalf."),
    h("div", { class: "steps3" },
      h("div", { class: "card" }, h("b", { text: "1" }), h("div", { text: "Sign in with your Google account" })),
      h("div", { class: "card" }, h("b", { text: "2" }), h("div", { text: "Upload your CV – update it any time" })),
      h("div", { class: "card" }, h("b", { text: "3" }), h("div", { text: "Get matching jobs with apply links" }))),
  );

  const done = d => {
    me = { user: d.user, has_cv: d.has_cv, is_admin: !!d.is_admin };
    go(d.has_cv ? "/jobs" : "/cv", { replace: true });  // replace: Back won't return to the sign-in page
  };
  const fail = e => { err.textContent = ""; err.append(msgBox(e.message)); };

  if (cfg.google_client_id) {
    signin.append(h("div", { class: "muted small", text: "Loading Google sign-in…" }));
    loadGoogle().then(() => {
      if (stale(seq)) return;
      google.accounts.id.initialize({
        client_id: cfg.google_client_id, ux_mode: "popup", auto_select: false,
        callback: async resp => {
          try { done(await api("auth", { method: "POST", body: { action: "login", credential: resp.credential } })); }
          catch (e) { fail(e); }
        },
      });
      signin.textContent = "";
      const box = h("div"); signin.append(box);
      google.accounts.id.renderButton(box, { theme: "filled_black", size: "large", shape: "pill", text: "continue_with", width: 300 });
    }).catch(() => { signin.textContent = ""; fail(new Error("Google sign-in could not load. Check your connection or disable blockers for this site.")); });
  } else if (cfg.dev_login) {
    const email = h("input", { type: "email", placeholder: "any email (local testing only)", "aria-label": "Email", required: true });
    signin.append(h("form", { class: "devlogin", onsubmit: async e => {
      e.preventDefault();
      try { done(await api("auth", { method: "POST", body: { action: "dev", email: email.value } })); } catch (x) { fail(x); }
    } }, email, h("button", { class: "btn", type: "submit" }, "Dev sign-in")));
    signin.append(h("div", { class: "small muted", text: "GOOGLE_CLIENT_ID is not set, so a local test sign-in is shown instead of Google." }));
  } else {
    signin.append(msgBox("Sign-in is not set up yet (GOOGLE_CLIENT_ID is missing on the server)."));
  }
}

let googlePromise;
function loadGoogle() {
  if (window.google && google.accounts) return Promise.resolve();
  return googlePromise ||= new Promise((res, rej) => {
    const s = document.createElement("script");
    s.src = "https://accounts.google.com/gsi/client"; s.async = true;
    s.onload = res; s.onerror = () => { googlePromise = null; rej(); };
    document.head.appendChild(s);
  });
}

// ------------------------------------------------------------------ page: My CV
async function pageCv(seq) {
  if (!cvData) cvData = await api("cv");
  if (stale(seq)) return;
  const status = h("div");
  view.append(backBtn("Back", "/jobs"), h("h1", { text: "My CV" }), takeFlash() || "", status);

  const fileInput = h("input", { type: "file", accept: ".pdf,.docx,.txt,.md", hidden: true });
  fileInput.addEventListener("change", () => { if (fileInput.files[0]) upload(fileInput.files[0]); fileInput.value = ""; });
  view.append(fileInput);

  async function upload(f) {
    status.textContent = "";
    if (!/\.(pdf|docx|txt|md)$/i.test(f.name)) return status.append(msgBox("Please choose a PDF, DOCX or TXT file."));
    if (f.size > 3 * 1024 * 1024) return status.append(msgBox("That file is larger than 3 MB. Please upload a smaller version."));
    status.append(h("div", { class: "msg info row" }, h("span", { class: "spin" }), "Uploading and reading " + f.name + "…"));
    try {
      const data = await new Promise((res, rej) => {
        const r = new FileReader();
        r.onload = () => res(String(r.result).split(",")[1] || "");
        r.onerror = () => rej(new Error("The file could not be opened."));
        r.readAsDataURL(f);
      });
      const hadCv = !!(cvData && cvData.cv);
      cvData = await api("cv", { method: "POST", body: { filename: f.name, data } });
      me.has_cv = true;
      if (jobsData && jobsData.results) jobsData.stale = true;
      flash = hadCv ? "CV updated. Your next search will use the new version." : "CV uploaded. Check the job titles below, then find jobs.";
      render(false);
    } catch (e) { status.textContent = ""; status.append(msgBox(e.message)); }
  }

  // every CV ever uploaded is kept as a backup; any of them can be downloaded or restored
  const versionsCard = () => {
    const list = cvData.versions || [];
    if (!list.length) return "";
    return h("div", { class: "card" },
      h("h2", { text: "CV history" }),
      h("p", { class: "small muted", text: "Every CV you upload is kept safely (encrypted) in your account. Download or restore any version." }),
      h("ul", { class: "versions" }, list.map(v => h("li", null,
        h("div", { class: "t" }, h("b", { text: v.filename }), v.current ? h("span", { class: "tag t-live", text: "In use" }) : "",
          h("div", { class: "small muted", text: `Version ${v.version} · uploaded ${fmtDate(v.uploaded_at)} · ${kb(v.size)}` })),
        h("div", { class: "row" },
          h("a", { class: "btn small ghost", href: "/api/cvfile?v=" + v.version, download: v.filename }, "Download"),
          v.current ? "" : h("button", { class: "btn small", type: "button", onclick: async e => {
            e.target.disabled = true;
            try {
              cvData = await api("cv", { method: "POST", body: { action: "restore", version: v.version } });
              me.has_cv = true;
              if (jobsData && jobsData.results) jobsData.stale = true;
              flash = `Version ${v.version} (${v.filename}) is now your CV. Your next search will use it.`;
              render(false);
            } catch (x) { e.target.disabled = false; toast(x.message); }
          } }, "Use this version"))))));
  };

  if (!cvData.cv) {
    const drop = h("label", { class: "drop", tabindex: "0", onkeydown: e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileInput.click(); } } },
      h("strong", { text: "Drop your CV here or click to choose" }), h("span", { class: "small muted", text: "PDF, DOCX or TXT · up to 3 MB" }));
    drop.addEventListener("click", () => fileInput.click());
    ["dragenter", "dragover"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove("over"); }));
    drop.addEventListener("drop", e => { const f = e.dataTransfer.files[0]; if (f) upload(f); });
    view.append(h("p", { class: "muted", text: "Upload your CV to get started. You can replace it any time – every new search reads your latest CV." }),
      h("div", { class: "card" }, drop), versionsCard());
    return;
  }

  const c = cvData.cv, p = cvData.profile, ed = cvData.edits;
  const ext = (c.filename.split(".").pop() || "").toUpperCase().slice(0, 4);
  view.append(h("div", { class: "card" },
    h("div", { class: "file" }, h("div", { class: "ic", text: ext }),
      h("div", null, h("b", { text: c.filename }), h("span", { class: "small muted", text: `Uploaded ${fmtDate(c.uploaded_at)} (${ago(c.uploaded_at)}) · ${kb(c.size)}` }))),
    h("div", { class: "row", style: "margin-top:16px" },
      h("button", { class: "btn", type: "button", onclick: () => fileInput.click() }, "Replace CV"),
      h("a", { class: "btn ghost", href: "/api/cvfile", download: c.filename }, "Download"),
      h("button", { class: "btn danger", type: "button", onclick: async () => {
        if (!confirm("Stop using this CV? It stays saved in your CV history and you can restore it any time. Your current job list will be cleared.")) return;
        try { cvData = await api("cv", { method: "DELETE" }); me.has_cv = false; jobsData = undefined; toast("CV removed – it's still in your CV history"); render(false); }
        catch (e) { status.textContent = ""; status.append(msgBox(e.message)); }
      } }, "Remove")),
    h("p", { class: "small muted", style: "margin:12px 0 0", text: "Each time you search, your latest CV is read again, so any changes are included automatically." })));

  // what we read + the user's own edits
  const card = h("div", { class: "card" }, h("h2", { text: "What we read from your CV" }), msgBox(p.warning, "warn") || "");
  const saveEdits = async patch => {
    try {
      prefs = await api("prefs", { method: "PUT", body: patch });
      cvData = await api("cv");
      if (jobsData && jobsData.results) jobsData.stale = true;
      render(false);
    } catch (e) { toast(e.message); }
  };
  const lc = s => s.toLowerCase();
  const without = (list, v) => list.filter(x => lc(x) !== lc(v));
  const chipList = (items, highlightN, onRemove) => h("div", { class: "chips" },
    items.length ? items.map((t, i) => h("span", { class: "chip" + (i < highlightN ? " on" : "") }, t,
      h("button", { type: "button", "aria-label": "Remove " + t, title: "Remove", onclick: () => onRemove(t) }, "×")))
      : h("span", { class: "small muted", text: "None yet – add some below." }));
  const addForm = (placeholder, max, onAdd) => {
    const inp = h("input", { type: "text", placeholder, maxlength: max, "aria-label": placeholder });
    return h("form", { class: "add", onsubmit: e => { e.preventDefault(); const v = inp.value.split(",").map(s => s.trim()).filter(Boolean); if (v.length) onAdd(v); } },
      inp, h("button", { class: "btn", type: "submit" }, "Add"));
  };
  card.append(
    h("label", { class: "fld" }, "Job titles ", h("small", { text: `· the first ${p.searched_count} (highlighted) are searched; all are used to rank matches` })),
    chipList(p.titles, p.searched_count, t => saveEdits(
      ed.extra_titles.some(x => lc(x) === lc(t)) ? { extra_titles: without(ed.extra_titles, t) } : { exclude_titles: [...ed.exclude_titles, t] })),
    addForm("Add a job title, e.g. Data Analyst", 80, vals => saveEdits({
      extra_titles: [...vals, ...ed.extra_titles.filter(x => !vals.some(v => lc(v) === lc(x)))],
      exclude_titles: ed.exclude_titles.filter(x => !vals.some(v => lc(v) === lc(x))) })),
    h("label", { class: "fld" }, "Skills ", h("small", { text: "· used to score how well each job fits you" })),
    chipList(p.skills, 0, s => saveEdits(
      ed.extra_skills.some(x => lc(x) === lc(s)) ? { extra_skills: without(ed.extra_skills, s) } : { exclude_skills: [...ed.exclude_skills, s] })),
    addForm("Add a skill, e.g. Excel", 60, vals => saveEdits({
      extra_skills: [...ed.extra_skills, ...vals.filter(v => !ed.extra_skills.some(x => lc(x) === lc(v)))],
      exclude_skills: ed.exclude_skills.filter(x => !vals.some(v => lc(v) === lc(x))) })),
  );
  const removed = ed.exclude_titles.length + ed.exclude_skills.length;
  if (removed) card.append(h("p", { class: "small muted", style: "margin:14px 0 0" }, `You removed ${removed} item${removed > 1 ? "s" : ""}. `,
    h("button", { class: "linkbtn", type: "button", onclick: () => saveEdits({ exclude_titles: [], exclude_skills: [] }) }, "Restore them")));
  view.append(card,
    h("div", { class: "row" }, h("button", { class: "btn big", type: "button", onclick: () => { runAfterOpen = true; go("/jobs"); } }, "Find jobs with this CV")),
    versionsCard());
}

// ------------------------------------------------------------------ page: preferences
async function pagePrefs(seq) {
  if (!prefs) prefs = await api("prefs");
  if (stale(seq)) return;
  const p = prefs;
  const sel = (id, opts, val) => h("select", { id }, opts.map(([v, t]) => h("option", { value: v, selected: String(v) === String(val) }, t)));
  const chk = (id, on, label, hint) => h("label", { class: "check" }, h("input", { type: "checkbox", id, checked: on }), h("span", null, label, hint ? h("span", { class: "muted", text: " " + hint }) : ""));
  const age = sel("age", [[7, "the last 7 days"], [14, "the last 14 days"], [30, "the last 30 days"], [60, "the last 60 days"]], p.max_age_days);
  const strict = sel("strict", [[50, "Close matches only"], [40, "Job title must match (recommended)"], [30, "Broad – skills alone are enough"]], p.min_score);
  const exclude = h("input", { type: "text", id: "exclude", maxlength: 300, placeholder: "e.g. Senior, Lead, Director", value: p.exclude_title_words.join(", ") });
  const regionSel = sel("region", (p.regions || []).map(r => [r.code, r.name]), p.region);
  const jkey = h("input", { type: "password", id: "jkey", maxlength: 200, autocomplete: "off", placeholder: p.has_jsearch_key ? "•••••••• (saved – type to replace)" : "X-RapidAPI-Key (optional)" });
  const status = h("div");

  const form = h("form", { class: "card", onsubmit: async e => {
    e.preventDefault();
    const body = {
      max_age_days: +age.value, min_score: +strict.value,
      exclude_title_words: exclude.value.split(",").map(s => s.trim()).filter(Boolean),
      region: regionSel.value,
      remote_anywhere: $("anywhere").checked, include_unclear_region: $("unclear").checked, check_live: $("checklive").checked,
    };
    if (jkey.value.trim()) body.jsearch_key = jkey.value.trim();
    try { prefs = await api("prefs", { method: "PUT", body }); if (jobsData && jobsData.results) jobsData.stale = true; toast("Preferences saved"); render(false); }
    catch (x) { status.textContent = ""; status.append(msgBox(x.message)); }
  } },
    h("div", { class: "grid" },
      h("div", null, h("label", { class: "fld", for: "age" }, "Show jobs posted within"), age),
      h("div", null, h("label", { class: "fld", for: "strict" }, "How close a match"), strict)),
    h("label", { class: "fld", for: "exclude" }, "Skip job titles containing ", h("small", { text: "· comma separated" })), exclude,
    h("label", { class: "fld", for: "region" }, "Your country ", h("small", { text: "· office jobs are searched here, and remote jobs must accept it" })), regionSel,
    h("label", { class: "fld" }, "Where"),
    chk("anywhere", p.remote_anywhere, "Also show remote jobs where the employer prefers other countries", "(tagged, so you decide)"),
    chk("unclear", p.include_unclear_region, "Show remote jobs that don't say which countries they accept", "(tagged “verify region”)"),
    chk("checklive", p.check_live, "Open each job post to confirm it's still live", "(runs in the background)"),
    h("details", { style: "margin-top:14px" }, h("summary", null, "Advanced: your own JSearch key for more results"),
      h("p", { class: "small muted", text: "JSearch (Google for Jobs) adds LinkedIn, Indeed, Glassdoor, bdjobs and company career pages. Get a free key at rapidapi.com → JSearch → Basic plan. It is stored encrypted in your account and never shown again." }),
      jkey,
      p.has_jsearch_key ? h("button", { class: "linkbtn", type: "button", style: "margin-top:8px", onclick: async () => {
        try { prefs = await api("prefs", { method: "PUT", body: { jsearch_key: "" } }); toast("Key removed"); render(false); } catch (x) { toast(x.message); }
      } }, "Remove saved key") : ""),
    status,
    h("div", { class: "row", style: "margin-top:20px" }, h("button", { class: "btn", type: "submit" }, "Save preferences")));

  // search mode: manual or automatic – saved on its own, so it doesn't mark the current job list as outdated
  const sc = p.schedule || { freq: "off", hour: 9, email: true };
  const autoOn = sc.freq !== "off";
  const radio = (val, label, hint) => h("label", { class: "check" },
    h("input", { type: "radio", name: "mode", value: val, checked: (val === "auto") === autoOn }),
    h("span", null, h("b", { text: label }), h("span", { class: "muted", text: " " + hint })));
  const freq = sel("freq", [["daily", "Every day"], ["2days", "Every 2 days"], ["3days", "Every 3 days"],
    ["weekly", "Every week"], ["2weeks", "Every 2 weeks"]], autoOn ? sc.freq : "daily");
  const hour = sel("hour", Array.from({ length: 24 }, (_, i) =>
    [i, new Date(2000, 0, 1, i).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })]), sc.hour);
  const mail = h("input", { type: "checkbox", id: "mail", checked: sc.email !== false });
  const tzName = (() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone; } catch { return ""; } })();
  const autoBox = h("div", { class: "autobox" },
    h("div", { class: "grid" },
      h("div", null, h("label", { class: "fld", for: "freq" }, "How often"), freq),
      h("div", null, h("label", { class: "fld", for: "hour" }, "At ", h("small", { text: tzName ? `· your time (${tzName})` : "· your time" })), hour)),
    h("label", { class: "check", style: "margin-top:12px" }, mail,
      h("span", null, "Email me when the search is done", h("span", { class: "muted", text: ` (to ${me.user.email})` }))));
  const schedCard = h("form", { class: "card", onsubmit: async e => {
    e.preventDefault();
    const auto = schedCard.querySelector("input[name=mode]:checked").value === "auto";
    const body = { schedule: { freq: auto ? freq.value : "off", hour: +hour.value, email: mail.checked, tz_offset: new Date().getTimezoneOffset() } };
    try {
      prefs = await api("prefs", { method: "PUT", body });
      if (jobsData) { jobsData.next_run = prefs.next_run; jobsData.mode = auto ? "auto" : "manual"; }
      toast(auto ? "Automatic search saved" : "Manual search saved"); render(false);
    } catch (x) { toast(x.message); }
  } },
    h("h2", { text: "Search mode" }),
    h("p", { class: "small muted", text: "You can search once a day. Choose whether you search yourself or we search for you." }),
    radio("manual", "Manual", "– you click “Find new jobs” (once a day)"),
    radio("auto", "Automatic", "– we search with your latest CV at the time you choose"),
    autoBox,
    h("p", { class: "small muted", style: "margin:12px 0 0", text: p.next_run ? `Next automatic search: ${fmtWhen(p.next_run)}.` : "" }),
    h("div", { class: "row", style: "margin-top:14px" }, h("button", { class: "btn", type: "submit" }, "Save search mode")));
  const syncMode = () => { autoBox.hidden = schedCard.querySelector("input[name=mode]:checked").value !== "auto"; };
  schedCard.addEventListener("change", e => { if (e.target.name === "mode") syncMode(); });
  syncMode();

  const danger = h("div", { class: "card" }, h("h2", { text: "Your account" }),
    h("p", { class: "small muted" }, "Signed in as ", h("b", { text: me.user.email }), ". Your CV, preferences and job lists are visible only to you and the site administrator."),
    h("button", { class: "btn danger", type: "button", onclick: async () => {
      if (!confirm("Delete your account? Your CV and every saved CV version, your preferences and job lists will be permanently deleted. This cannot be undone.")) return;
      try { await api("account", { method: "DELETE" }); } catch (x) { return toast(x.message); }
      clearState(); location.replace("/");
    } }, "Delete my account and data"));
  view.append(backBtn("Back", "/jobs"), h("h1", { text: "Preferences" }), h("p", { class: "muted", text: "These apply to your next search." }), form, schedCard, danger);
}

// ------------------------------------------------------------------ page: job list
let runAfterOpen = false;
const DEFAULT_REGION = "Bangladesh";  // lists saved before the country choice was added
const isLocal = j => j.where_kind === "local" || j.where_kind === "bangladesh";
const isOpen = j => j.where_kind === "remote" || isLocal(j);
/** The location tag of a job; region = the country the list was searched for. */
function whereTag(j, region) {
  const r = region || j.region || DEFAULT_REGION;
  const t = isLocal(j) ? ["t-bd", `${r} office`] : {
    remote: ["t-rm", `Remote · ${r} OK`], remote_unclear: ["t-uc", "Remote · verify region"],
    remote_other: ["t-ot", "Remote · other regions preferred"] }[j.where_kind];
  return t ? h("span", { class: "tag " + t[0], text: t[1] }) : "";
}
const listRegion = () => (jobsData && jobsData.results && jobsData.results.region) || DEFAULT_REGION;

async function pageJobs(seq) {
  if (!me.has_cv) {
    view.append(h("h1", { text: "Jobs for you" }), h("div", { class: "card empty" },
      h("h2", { text: "Upload your CV to get started" }),
      h("p", { class: "muted", text: "We read your CV to find jobs that match your experience and skills." }),
      h("a", { class: "btn big", href: "/cv", "data-link": true }, "Upload my CV")));
    return;
  }
  if (jobsData === undefined) jobsData = await api("jobs");
  if (stale(seq)) return;
  if (runAfterOpen) {
    runAfterOpen = false;
    if (jobsData.can_search) { runSearch(); return; }  // not awaited: the search screen shows at once
    flash = "You've already searched today. Your next search is available " + fmtWhen(jobsData.next_search_at) + ".";
  }
  // a scheduled search was missed (the server's cron didn't reach it yet): run it now, once per visit
  const due = jobsData.next_run && Date.parse(jobsData.next_run) < Date.now() - 10 * 60 * 1000;
  if (due && jobsData.can_search && !searching && !catchUpTried) { catchUpTried = true; runSearch(true); return; }
  if (searching) return showSearching();

  const res = jobsData.results;
  // one search a day: once used, the button is disabled until the user's local midnight
  const searchBtn = (cls, label) => jobsData.can_search
    ? h("button", { class: cls, type: "button", onclick: runSearch }, label)
    : h("button", { class: cls, type: "button", disabled: true, title: "You can search once a day" }, "Next search " + fmtWhen(jobsData.next_search_at));
  view.append(h("div", { class: "spread" }, h("h1", { text: "Jobs for you" }), searchBtn("btn", res ? "Find new jobs" : "Find jobs")),
    jobTabs("/jobs"), takeFlash() || "");
  if (!res) {
    view.append(h("div", { class: "card empty" }, h("h2", { text: "No job list yet" }),
      h("p", { class: "muted", text: jobsData.mode === "auto"
        ? "Automatic search is on – your list appears here after the next run" + (jobsData.next_run ? ` (${fmtWhen(jobsData.next_run)})` : "") + ". You can also search now (once a day)."
        : "Click Find jobs. It takes about 15–40 seconds to search all job sites. You can search once a day." }),
      searchBtn("btn big", "Find jobs")));
    return;
  }
  view.append(h("p", { class: "small muted", style: "margin:0" },
    `${res.auto ? "Updated automatically" : "Updated"} ${ago(res.ran_at)} · from ${res.cv_filename} · ${res.scanned} jobs scanned`,
    res.removed_expired ? ` · ${res.removed_expired} expired removed` : "",
    jobsData.next_run ? ` · next automatic search ${fmtWhen(jobsData.next_run)}` : ""));
  if (jobsData.stale) view.append(msgBox("Your CV or preferences changed since this list was made. Click “Find new jobs” to include the changes.", "warn"));

  const q = h("input", { type: "search", placeholder: "Search title, company, skill…", "aria-label": "Search jobs", value: listFilter.q });
  const region = res.region || DEFAULT_REGION;
  const kind = h("select", { "aria-label": "Show" }, [["all", "All jobs"], ["open", "Open to " + region], ["local", region + " office"], ["new", "New since last time"]]
    .map(([v, t]) => h("option", { value: v, selected: v === listFilter.kind }, t)));
  const sort = h("select", { "aria-label": "Sort by" }, Object.entries(SORTS)
    .map(([v, [t]]) => h("option", { value: v, selected: v === listFilter.sort }, t)));
  const list = h("ul", { class: "jobs" }), status = h("div", { class: "status", id: "livestatus", "aria-live": "polite" });
  const more = h("button", { class: "btn ghost more", type: "button" });
  view.append(h("div", { class: "toolbar" }, q, kind, sort), status, list, more);

  const draw = () => {
    const s = listFilter.q.toLowerCase().trim();
    const vis = res.jobs.filter(j => {
      if (listFilter.kind === "open" && !isOpen(j)) return false;
      if (listFilter.kind === "local" && !isLocal(j)) return false;
      if (listFilter.kind === "new" && !j.is_new) return false;
      return !s || [j.title, j.company, j.where, (j.matched || []).join(" "), j.description].join(" ").toLowerCase().includes(s);
    });
    vis.sort((SORTS[listFilter.sort] || SORTS.score)[1]);
    list.textContent = "";
    if (!vis.length) list.append(h("li", { class: "card empty muted" }, res.jobs.length ? "No jobs match this search." :
      "No matching live jobs right now. Try adding more job titles on My CV, or “Broad” matching in Preferences."));
    vis.slice(0, listFilter.limit).forEach(j => list.append(jobItem(j, draw, region)));
    more.hidden = vis.length <= listFilter.limit;
    more.textContent = `Show more (${vis.length - listFilter.limit} more)`;
    status.textContent = `${vis.length} job${vis.length === 1 ? "" : "s"}` + liveText();
  };
  let t;
  q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { listFilter.q = q.value; listFilter.limit = 30; draw(); }, 150); });
  kind.addEventListener("change", () => { listFilter.kind = kind.value; listFilter.limit = 30; draw(); });
  sort.addEventListener("change", () => { listFilter.sort = sort.value; listFilter.limit = 30; draw(); });
  more.addEventListener("click", () => { listFilter.limit += 30; draw(); });
  draw();
  startLiveCheck();
}

// ------------------------------------------------------------------ sorting, tabs and the "applied" tick
const time = s => { const t = s ? new Date(s).getTime() : NaN; return isNaN(t) ? null : t; };
const byNullsLast = (a, b, dir) => a === null ? (b === null ? 0 : 1) : b === null ? -1 : dir * (a - b);
const SORTS = {
  score: ["Sort: best match", (a, b) => b.score - a.score],
  newest: ["Sort: newest first", (a, b) => byNullsLast(time(a.posted_at), time(b.posted_at), -1) || b.score - a.score],
  deadline: ["Sort: apply-by date (soonest)", (a, b) => byNullsLast(time(a.deadline || a.expires_at), time(b.deadline || b.expires_at), 1) || b.score - a.score],
};

const tabCounts = () => ({
  "/jobs": jobsData && jobsData.results ? jobsData.results.jobs.length : 0,
  "/applied": applied ? applied.jobs.length : (jobsData && jobsData.applied_count) || 0,
  "/removed": removedJobs ? removedJobs.jobs.length : (jobsData && jobsData.removed_count) || 0,
});
function jobTabs(active) {
  const n = tabCounts();
  const tab = (href, label) => h("a", { href, "data-link": true, "aria-current": href === active ? "page" : null }, label, h("span", { class: "n", text: String(n[href]) }));
  return h("nav", { class: "tabs", "aria-label": "Job lists" }, tab("/jobs", "Matches"), tab("/applied", "Applied"), tab("/removed", "Removed"));
}
function refreshTabCounts() {
  const n = tabCounts();
  for (const el of document.querySelectorAll(".tabs .n")) el.textContent = n[el.parentElement.getAttribute("href")];
}

/** Move a job out of the match list for good: part = "applied" (✓) or "removed" (×). Either can be undone on its tab. */
async function moveJob(part, j) {
  const out = await api(part, { method: "POST", body: { action: "add", id: j.id } });
  const res = jobsData && jobsData.results;
  if (res) res.jobs = res.jobs.filter(x => x.id !== j.id);
  if (jobsData) jobsData[part + "_count"] = out[part + "_count"];
  if (part === "applied") applied = undefined; else removedJobs = undefined;  // reload that tab next time it opens
  refreshTabCounts();
}
const markApplied = j => moveJob("applied", j);

function jobItem(j, redraw, region) {
  const li = h("li", { class: "jobli" }, jobRow(j, region));
  const act = (part, cls, label, aria, done) => h("button", { class: cls, type: "button", title: label, "aria-label": aria,
    onclick: async e => {
      const b = e.currentTarget; b.disabled = true;
      try {
        await moveJob(part, j);
        li.classList.add("leaving");
        setTimeout(() => { li.remove(); redraw && redraw(); }, 260);
        toast(done);
      } catch (x) { b.disabled = false; toast(x.message); }
    } }, part === "applied" ? "✓" : "×");
  li.append(act("removed", "tick rm", "Remove – don't show this job again", "Remove " + j.title + " from my list", "Removed – you can restore it on the Removed tab"),
    act("applied", "tick", "Mark as applied", "Mark " + j.title + " as applied", "Moved to Applied"));
  return li;
}

function jobRow(j, region) {
  const tags = h("div", { class: "tags" },
    j.is_new ? h("span", { class: "tag t-new", text: "NEW" }) : "",
    whereTag(j, region),
    j.live === "live" ? h("span", { class: "tag t-live", text: "✓ Live" }) : "");
  const sub = [j.company || "Company not stated", j.posted_at ? "Posted " + fmtDate(j.posted_at) : "", j.salary].filter(Boolean).join(" · ");
  return h("a", { class: "jobrow", href: "/jobs/" + j.id, "data-link": true, "data-id": j.id },
    h("div", { class: "t" }, h("h3", { text: j.title }), h("div", { class: "sub", text: sub }), tags),
    h("div", { class: "score", title: "How well this job matches your CV (0–100)" }, String(j.score), h("small", { text: "match" })));
}

function showSearching() {
  view.textContent = "";
  const line = h("b", { text: searchingScheduled ? "Running your scheduled search…" : "Searching job sites…" }), sub = h("div", { class: "small muted", text: "This usually takes 15–40 seconds." });
  view.append(h("h1", { text: "Jobs for you" }), h("div", { class: "card row", role: "status" }, h("span", { class: "spin" }), h("div", null, line, sub)));
  const steps = ["Reading your latest CV…", "Searching remote job boards…", "Searching listings in your country…", "Removing expired and duplicate posts…", "Scoring jobs against your CV…", "Almost there…"];
  const t0 = Date.now();
  const timer = setInterval(() => {
    if (!line.isConnected) return clearInterval(timer);
    const s = Math.round((Date.now() - t0) / 1000);
    line.textContent = steps[Math.min(steps.length - 1, Math.floor(s / 7))];
    sub.textContent = `${s} seconds · usually 15–40 seconds`;
  }, 1000);
}

let catchUpTried = false, searchingScheduled = false;
async function runSearch(scheduled) {
  if (searching) return;
  searching = true; liveGen++;
  searchingScheduled = scheduled === true;  // (a click passes an Event here, not true)
  if (location.pathname === "/jobs") showSearching();
  try {
    jobsData = await api("jobs", { method: "POST" });
    listFilter = { ...NEW_FILTER(), sort: listFilter.sort };
    const n =jobsData.results.jobs.length, nNew = jobsData.results.jobs.filter(j => j.is_new).length;
    flash = n ? `Found ${n} matching job${n > 1 ? "s" : ""}${nNew ? ` (${nNew} new)` : ""}.` : "";
  } catch (e) {
    if (e.status === 401) { searching = false; return; }
    flash = "";
    toast(e.message);
  }
  searching = false;
  if (location.pathname === "/jobs") render(false);
}

// ------------------------------------------------------------------ background live check (results are saved on the server)
let liveState = { total: 0, done: 0, running: false };
const liveText = () => {
  if (!liveState.total) return "";
  return liveState.running ? ` · checking posts are still live (${liveState.done} of ${liveState.total})…` : " · live check done";
};

async function startLiveCheck() {
  const res = jobsData && jobsData.results;
  if (!res || (liveState.running && liveState.gen === liveGen)) return;
  const queue = res.jobs.filter(j => !j.live).map(j => j.id);
  if (!queue.length) return;
  const gen = liveGen, tries = {};
  liveState = { total: queue.length, done: 0, running: true, gen };
  while (queue.length && gen === liveGen) {
    const batch = queue.splice(0, 25);
    let out;
    try { out = await api("check", { method: "POST", body: { ids: batch } }); }
    catch { break; }
    if (gen !== liveGen) break;
    const removed = new Set(out.removed || []);
    for (const id of batch) {
      const j = res.jobs.find(x => x.id === id);
      if (!j) continue;
      if (removed.has(id)) {
        res.jobs = res.jobs.filter(x => x.id !== id); res.removed_expired = (res.removed_expired || 0) + 1; liveState.done++;
        const row = document.querySelector(`.jobrow[data-id="${id}"]`);
        if (row) { row.classList.add("gone"); setTimeout(() => row.parentElement && row.parentElement.remove(), 1200); }
      } else if (out.updated && out.updated[id]) {
        Object.assign(j, out.updated[id]); liveState.done++;
        const row = document.querySelector(`.jobrow[data-id="${id}"]`);
        if (row && j.live === "live") row.replaceWith(jobRow(j, res.region));
      } else if ((tries[id] = (tries[id] || 0) + 1) < 2) {
        queue.push(id);  // not reached in time – try once more
      } else { j.live = "not checked: ran out of time"; liveState.done++; }
    }
    const st = $("livestatus");
    if (st) st.textContent = st.textContent.replace(/ · (checking|live check).*$/, "") + liveText();
  }
  if (liveState.gen !== gen) return;  // a newer search took over
  liveState.running = false;
  const st = $("livestatus");
  if (st && gen === liveGen) st.textContent = st.textContent.replace(/ · (checking|live check).*$/, "") + liveText();
}

// ------------------------------------------------------------------ page: one job
async function pageJob(id, seq) {
  if (jobsData === undefined) jobsData = await api("jobs");
  if (stale(seq)) return;
  const j = jobsData.results && jobsData.results.jobs.find(x => x.id === id);
  view.append(backBtn("Back to jobs", "/jobs"));
  if (!j) {
    view.append(h("div", { class: "card empty" }, h("h2", { text: "This job is no longer in your list" }),
      h("p", { class: "muted", text: "It may have expired, you marked it as applied or removed it, or you ran a new search." }),
      h("div", { class: "row", style: "justify-content:center" },
        h("a", { class: "btn", href: "/jobs", "data-link": true }, "See all jobs"),
        h("a", { class: "btn ghost", href: "/applied", "data-link": true }, "Applied jobs"))));
    return;
  }
  const appliedBtn = h("button", { class: "btn ghost big", type: "button", onclick: async () => {
    appliedBtn.disabled = true;
    try { await markApplied(j); flash = `“${j.title}” moved to Applied.`; go("/applied", { replace: true }); }
    catch (x) { appliedBtn.disabled = false; toast(x.message); }
  } }, "✓ Mark as applied");
  const removeBtn = h("button", { class: "btn danger big", type: "button", title: "Don't show this job again", onclick: async () => {
    removeBtn.disabled = true;
    try { await moveJob("removed", j); flash = `“${j.title}” removed. You can restore it on the Removed tab.`; go("/jobs", { replace: true }); }
    catch (x) { removeBtn.disabled = false; toast(x.message); }
  } }, "× Remove");
  const post = safeUrl(j.post_url), apply = safeUrl(j.apply_url) || post;
  const live = j.live === "live" ? ["live-ok", "✓ Post page checked: live"] :
    !j.live ? ["live-u", "Not checked yet"] : ["live-u", j.live[0].toUpperCase() + j.live.slice(1)];
  const fact = (label, value, cls) => value ? h("div", null, h("span", { text: label }), h("b", { class: cls || null, text: value })) : "";
  view.append(h("article", { class: "card" },
    h("div", { class: "spread" }, h("h1", { text: j.title }),
      h("div", { class: "score", title: "How well this job matches your CV (0–100)" }, String(j.score), h("small", { text: "match" }))),
    h("div", { class: "tags" },
      j.is_new ? h("span", { class: "tag t-new", text: "NEW" }) : "",
      whereTag(j, listRegion())),
    h("div", { class: "facts" },
      fact("Company", j.company || "Not stated"), fact("Where", j.where), fact("Posted", fmtDate(j.posted_at)),
      fact("Apply by", fmtDate(j.deadline)), fact("Salary", j.salary), fact("Type", j.job_type),
      fact("Employer location", j.hq), fact("Source", [j.source, ...(j.also_on || [])].join(", ")),
      fact("Status", live[1], live[0])),
    h("div", { class: "actions" },
      apply ? h("a", { class: "btn big", href: apply, target: "_blank", rel: "noopener noreferrer" }, apply !== post ? "Apply ↗" : "Apply on the job post ↗") : "",
      post && apply !== post ? h("a", { class: "btn ghost big", href: post, target: "_blank", rel: "noopener noreferrer" }, "View job post ↗") : "",
      appliedBtn, removeBtn),
    j.matched && j.matched.length ? h("p", { class: "small muted" }, h("b", { text: "Why it matches you: " }), j.matched.join(", ")) : "",
    j.where_kind === "remote_other" || j.where_kind === "remote_unclear"
      ? msgBox("Check the description for location rules before applying – the employer may prefer candidates from certain countries.", "warn") : "",
  ), h("div", { class: "card" }, h("h2", { text: "Job description" }),
    h("div", { class: "desc", text: j.description || "No description provided by the source – open the job post." })));
}

// ------------------------------------------------------------------ pages: applied jobs and removed jobs
const LIST_PAGES = {
  applied: { path: "/applied", stamp: "applied_at", stampLabel: "Applied", tag: ["t-applied", "✓ Applied"], undo: "Not applied",
    emptyTitle: "No applied jobs yet",
    emptyText: "Tap ✓ next to a job after you apply. It moves here and won't show up in your searches again.",
    intro: n => `${n} job${n === 1 ? "" : "s"} you applied to. These are left out of every search.` },
  removed: { path: "/removed", stamp: "removed_at", stampLabel: "Removed", tag: ["t-removed", "× Removed"], undo: "Restore",
    emptyTitle: "No removed jobs",
    emptyText: "Tap × next to a job you're not interested in. It moves here and won't show up in your searches again.",
    intro: n => `${n} job${n === 1 ? "" : "s"} you removed. These are left out of every search – restore one to see it again.` },
};

async function pageList(part, seq) {
  const cfgL = LIST_PAGES[part];
  let data = part === "applied" ? applied : removedJobs;
  if (!data) data = await api(part);
  if (part === "applied") applied = data; else removedJobs = data;
  if (jobsData === undefined && me.has_cv) jobsData = await api("jobs");
  if (stale(seq)) return;
  view.append(h("h1", { text: "Jobs for you" }), jobTabs(cfgL.path), takeFlash() || "");
  if (!data.jobs.length) {
    view.append(h("div", { class: "card empty" }, h("h2", { text: cfgL.emptyTitle }),
      h("p", { class: "muted", text: cfgL.emptyText }),
      h("a", { class: "btn", href: "/jobs", "data-link": true }, "Go to my matches")));
    return;
  }
  view.append(h("p", { class: "small muted", text: cfgL.intro(data.jobs.length) }));
  const list = h("ul", { class: "jobs" });
  for (const j of data.jobs) {
    const post = safeUrl(j.post_url), apply = safeUrl(j.apply_url) || post;
    const sub = [j.company || "Company not stated", j.where, cfgL.stampLabel + " " + fmtDate(j[cfgL.stamp])].filter(Boolean).join(" · ");
    const undo = h("button", { class: "btn small ghost", type: "button", onclick: async () => {
      undo.disabled = true;
      try {
        await api(part, { method: "POST", body: { action: "remove", key: j.key } });
        if (part === "applied") applied = undefined; else removedJobs = undefined;
        jobsData = undefined;  // the job may come back into the current match list
        toast("Moved back to your matches"); render(false);
      } catch (x) { undo.disabled = false; toast(x.message); }
    } }, cfgL.undo);
    list.append(h("li", { class: "card applied-card" },
      h("div", { class: "t" }, h("h3", { text: j.title }), h("div", { class: "small muted", text: sub }),
        h("div", { class: "tags" }, h("span", { class: "tag " + cfgL.tag[0], text: cfgL.tag[1] }), whereTag(j))),
      h("div", { class: "row" },
        post ? h("a", { class: "btn small ghost", href: post, target: "_blank", rel: "noopener noreferrer" }, "Job post ↗") : "",
        apply && apply !== post ? h("a", { class: "btn small ghost", href: apply, target: "_blank", rel: "noopener noreferrer" }, "Application ↗") : "",
        undo)));
  }
  view.append(list);
}
const pageApplied = seq => pageList("applied", seq);
const pageRemoved = seq => pageList("removed", seq);

// ------------------------------------------------------------------ page: admin (owner only; the server enforces it)
async function pageAdmin(seq) {
  const d = await api("admin-users");
  if (stale(seq)) return;
  const users = d.users || [];
  const withCv = users.filter(u => u.cv).length;
  const q = h("input", { type: "search", placeholder: "Search by email, name or CV file", "aria-label": "Search users" });
  const body = h("tbody");
  const cvLink = (u, v, label) => h("a", { href: `/api/admin-cvfile?uid=${u.uid}${v ? "&v=" + v : ""}`, download: "" }, label);
  const fill = () => {
    const s = q.value.trim().toLowerCase();
    body.textContent = "";
    const list = users.filter(u => !s || [u.email, u.name, u.cv && u.cv.filename].some(x => x && x.toLowerCase().includes(s)));
    for (const u of list) body.append(h("tr", null,
      h("td", null, h("a", { href: "/admin/" + u.uid, "data-link": true }, h("b", { text: u.email })), h("div", { class: "small muted", text: u.name })),
      h("td", { text: fmtDate(u.created_at) }),
      h("td", { text: u.last_login ? ago(u.last_login) : "" }),
      h("td", null, u.cv ? [cvLink(u, null, u.cv.filename), h("div", { class: "small muted", text: `v${u.cv.version} · ${kb(u.cv.size)} · ${fmtDate(u.cv.uploaded_at)}` })] : h("span", { class: "muted", text: "—" })),
      h("td", { text: String(u.versions) }),
      h("td", { text: u.last_search ? `${u.last_search.matches} jobs · ${ago(u.last_search.ran_at)}` : "—" })));
    if (!list.length) body.append(h("tr", null, h("td", { colspan: "6", class: "muted", text: "No users match." })));
  };
  q.addEventListener("input", fill);
  fill();
  view.append(
    h("h1", { text: "Users" }),
    h("p", { class: "muted", text: `${users.length} account${users.length === 1 ? "" : "s"} · ${withCv} with a CV. Only you can open this page; every view and download is logged.` }),
    h("div", { class: "card" }, q, h("div", { class: "tablewrap" },
      h("table", { class: "users" },
        h("thead", null, h("tr", null, ...["User", "Joined", "Last login", "Current CV", "Versions", "Last search"].map(t => h("th", { text: t })))),
        body))),
    h("details", { class: "card" }, h("summary", null, "Admin activity log (latest 50)"),
      h("table", { class: "mini" }, h("tbody", null, (d.audit || []).map(a =>
        h("tr", null, h("td", { text: `${fmtDate(a.at)} ${new Date(a.at).toLocaleTimeString()}` }), h("td", { text: a.action + (a.target ? " · " + a.target : "") })))))));
}

async function pageAdminUser(uid, seq) {
  const d = await api("admin-user?uid=" + uid);
  if (stale(seq)) return;
  const a = d.account, p = d.prefs;
  const fact = (k, v) => v ? h("div", null, h("span", { text: k }), v) : "";
  const list = xs => xs && xs.length ? xs.join(", ") : "—";
  view.append(
    backBtn("All users", "/admin"),
    h("h1", { text: a.email }),
    h("div", { class: "facts" }, fact("Name", a.name), fact("Joined", fmtDate(a.created_at)), fact("Last login", a.last_login ? ago(a.last_login) : ""),
      fact("Last search", d.last_search ? `${d.last_search.matches} jobs · ${fmtDate(d.last_search.ran_at)}` : "never")),
    h("div", { class: "card" }, h("h2", { text: `CV versions (${d.versions.length})` }),
      d.versions.length ? h("ul", { class: "versions" }, d.versions.map(v => h("li", null,
        h("div", { class: "t" }, h("b", { text: v.filename }), v.current ? h("span", { class: "tag t-live", text: "In use" }) : "",
          h("div", { class: "small muted", text: `Version ${v.version} · uploaded ${fmtDate(v.uploaded_at)} · ${kb(v.size)}` })),
        h("a", { class: "btn small ghost", href: `/api/admin-cvfile?uid=${d.uid}&v=${v.version}`, download: v.filename }, "Download"))))
        : h("p", { class: "muted", text: "No CV uploaded." })),
    h("div", { class: "card" }, h("h2", { text: "Preferences" }),
      h("table", { class: "mini" }, h("tbody", null,
        [["Extra titles", list(p.extra_titles)], ["Removed titles", list(p.exclude_titles)], ["Extra skills", list(p.extra_skills)],
         ["Removed skills", list(p.exclude_skills)], ["Skip title words", list(p.exclude_title_words)],
         ["Country", ((p.regions || []).find(r => r.code === p.region) || {}).name || p.region || "—"],
         ["Max job age", p.max_age_days + " days"], ["Min score", String(p.min_score)],
         ["Own JSearch key", p.has_jsearch_key ? "saved (hidden)" : "no"],
         ["Titles searched last time", list(d.last_search && d.last_search.titles)]]
          .map(([k, v]) => h("tr", null, h("td", { text: k }), h("td", { text: v })))))));
}

function pageNotFound() {
  view.append(backBtn("Back", "/jobs"), h("div", { class: "card empty" }, h("h2", { text: "Page not found" }),
    h("a", { class: "btn", href: "/jobs", "data-link": true }, "Go to my jobs")));
}

render(true);
})();
