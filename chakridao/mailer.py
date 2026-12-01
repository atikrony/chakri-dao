"""Sends the "your automatic job search is done" email.

Configure ONE of these in the environment (Vercel → Settings → Environment Variables):

  Resend (HTTP API, https://resend.com):
    RESEND_API_KEY, MAIL_FROM            e.g. MAIL_FROM = "Chakri Dao <jobs@yourdomain.com>"

  Any SMTP server (Gmail with an app password, Brevo, Zoho, ...):
    SMTP_HOST, SMTP_PORT (587 = STARTTLS, 465 = SSL), SMTP_USER, SMTP_PASSWORD, MAIL_FROM (optional)

APP_URL is the site link in the email (default: the Vercel production address).
Emails only go to the account's own, Google-verified address, and never contain CV data.
"""
from __future__ import annotations

import html
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

import requests


def configured() -> bool:
    return bool((os.environ.get("RESEND_API_KEY") and os.environ.get("MAIL_FROM")) or
                (os.environ.get("SMTP_HOST") and os.environ.get("SMTP_USER") and os.environ.get("SMTP_PASSWORD")))


def app_url() -> str:
    url = os.environ.get("APP_URL") or os.environ.get("VERCEL_PROJECT_PRODUCTION_URL") or "http://localhost:8000"
    url = url.rstrip("/")
    return url if url.startswith(("http://", "https://")) else "https://" + url


def send(to: str, subject: str, text: str, html_body: str) -> None:
    """Raises on failure (the caller logs it without personal data)."""
    if "\n" in to or "\r" in to or "@" not in to:
        raise ValueError("invalid recipient")
    if os.environ.get("RESEND_API_KEY") and os.environ.get("MAIL_FROM"):
        r = requests.post("https://api.resend.com/emails", timeout=15,
                          headers={"Authorization": f"Bearer {os.environ['RESEND_API_KEY']}"},
                          json={"from": os.environ["MAIL_FROM"], "to": [to], "subject": subject,
                                "text": text, "html": html_body})
        if r.status_code >= 300:
            raise RuntimeError(f"Resend answered HTTP {r.status_code}")
        return
    host, user = os.environ["SMTP_HOST"], os.environ["SMTP_USER"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    msg = EmailMessage()
    msg["From"] = os.environ.get("MAIL_FROM") or formataddr(("Chakri Dao", user))
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=15) as s:
            s.login(user, os.environ["SMTP_PASSWORD"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as s:
            s.starttls(context=ctx)
            s.login(user, os.environ["SMTP_PASSWORD"])
            s.send_message(msg)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def search_done(to: str, name: str, total: int, new: int, top: list[dict]) -> None:
    """The email a user gets when their automatic search has finished. Job titles come from public job
    feeds (untrusted), so everything is HTML-escaped; no CV content is ever included."""
    url = app_url()
    jobs_url, prefs_url = url + "/jobs", url + "/preferences"
    first = (name or "").split(" ")[0] or "there"

    if total:
        match = lambda n: "matches" if n == 1 else "match"
        subject = (f"{_plural(new, 'new job')} {match(new)} your CV – apply today" if new
                   else f"{_plural(total, 'job')} {match(total)} your CV – your search is ready")
        headline = f"We found {_plural(total, 'job')} that match your CV"
        summary = (f"Your automatic job search has finished. {_plural(new, 'job')} {'is' if new == 1 else 'are'} "
                   f"new since your last search." if new else
                   "Your automatic job search has finished. There are no new posts since last time, "
                   "but these matches are still open.")
    else:
        subject = "Your job search is done – no new matches today"
        headline = "No matching jobs this time"
        summary = ("Your automatic job search has finished, but no live jobs matched your CV this time. "
                   "Adding more job titles on the My CV page, or choosing broader matching in Preferences, "
                   "usually helps.")
    preheader = summary[:110]

    def where(j):
        return " · ".join(x for x in (j.get("company") or "Company not stated", j.get("where") or "") if x)

    # ---------- plain-text version (for mail apps that don't show HTML)
    lines = [f"Hi {first},", "", headline + ".", summary, ""]
    if top:
        lines.append("Your top matches:")
        for j in top:
            lines.append(f"  • {j['title']} – {where(j)} ({j.get('score', 0)}% match)")
        lines.append("")
    lines += [
        "Good jobs fill up fast, so it's best to apply within a few days.",
        f"Open your job list to read each post and apply: {jobs_url}",
        "",
        "Tip: after you apply, tap ✓ next to the job. It moves to your Applied list and won't show up in your searches again.",
        "",
        "Good luck!",
        "Chakri Dao",
        "",
        "—",
        "You're getting this email because automatic search is turned on for your account.",
        f"To change how often we search, or to stop these emails, go to Preferences: {prefs_url}",
    ]
    text = "\n".join(lines)

    # ---------- HTML version (table layout + inline styles: what email apps render reliably)
    e = html.escape
    green, ink, mute, line = "#006a4e", "#17201c", "#5b6862", "#e0e6e3"
    rows = "".join(f"""
      <tr><td style="padding:12px 0;border-top:1px solid {line}">
        <div style="font-size:15px;font-weight:600;color:{ink}">{e(j['title'])}</div>
        <div style="font-size:13px;color:{mute};margin-top:2px">{e(where(j))}</div>
      </td>
      <td style="padding:12px 0 12px 12px;border-top:1px solid {line};text-align:right;vertical-align:top;white-space:nowrap">
        <span style="display:inline-block;background:#e3f1ec;color:{green};font-size:13px;font-weight:700;border-radius:8px;padding:3px 8px">{int(j.get('score', 0))}%</span>
      </td></tr>""" for j in top)
    top_block = f"""
    <p style="margin:24px 0 4px;font-size:13px;font-weight:600;color:{mute};text-transform:uppercase;letter-spacing:.04em">Your top matches</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse">{rows}</table>
    {f'<p style="margin:8px 0 0;font-size:13px;color:{mute}">…and {total - len(top)} more on the site.</p>' if total > len(top) else ''}""" if top else ""

    html_body = f"""<!doctype html><html><body style="margin:0;padding:0;background:#f5f7f6">
<span style="display:none;max-height:0;overflow:hidden;opacity:0">{e(preheader)}</span>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f5f7f6;padding:24px 12px">
 <tr><td align="center">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border:1px solid {line};border-radius:16px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:{ink}">
   <tr><td style="padding:22px 28px 0;font-size:16px;font-weight:700;color:{green}">Chakri Dao <span style="font-weight:400;color:{mute};font-size:13px">চাকরি দাও</span></td></tr>
   <tr><td style="padding:16px 28px 28px;line-height:1.55;font-size:15px">
    <p style="margin:0 0 6px">Hi {e(first)},</p>
    <h1 style="margin:0 0 10px;font-size:22px;line-height:1.3;color:{ink}">{e(headline)}</h1>
    <p style="margin:0;color:{ink}">{e(summary)}</p>
    {top_block}
    <table role="presentation" cellpadding="0" cellspacing="0" style="margin:26px 0 8px"><tr><td style="border-radius:10px;background:{green}">
      <a href="{e(jobs_url)}" style="display:inline-block;padding:13px 26px;color:#ffffff;font-size:15px;font-weight:700;text-decoration:none;border-radius:10px">{'See all jobs and apply' if total else 'Open Chakri Dao'}</a>
    </td></tr></table>
    {f'<p style="margin:14px 0 0;font-size:14px;color:{mute}">Good jobs fill up fast, so it’s best to apply within a few days. After you apply, tap <b>✓</b> next to the job: it moves to your Applied list and won’t show up in your searches again.</p>' if total else ''}
    <p style="margin:20px 0 0">Good luck!<br>Chakri Dao</p>
   </td></tr>
   <tr><td style="padding:16px 28px;border-top:1px solid {line};font-size:12px;line-height:1.5;color:{mute}">
    You’re getting this email because automatic search is turned on for your account.
    <a href="{e(prefs_url)}" style="color:{green}">Change how often we search or stop these emails</a>.
   </td></tr>
  </table>
 </td></tr>
</table></body></html>"""
    send(to, subject, text, html_body)
