"""Outgoing email over SMTP, configured by the SMTP_* settings in backend/.env.

Gmail only needs SMTP_USER and SMTP_PASSWORD, which `python -m scripts.setup_mail` sets.
Without settings nothing is sent: the message is written to the server log, so
password reset can still be used while developing.

Check your settings (from the backend/ folder):
    python -m app.mail you@example.com
"""

import html as markup
import logging
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage
from email.utils import formataddr

from dotenv import load_dotenv

from .db import ENV_FILE
from .hosting import setting

load_dotenv(ENV_FILE)
log = logging.getLogger("uvicorn.error")


def is_gmail(address: str) -> bool:
    return address.lower().endswith(("@gmail.com", "@googlemail.com"))


def _password() -> str:
    password = setting("SMTP_PASSWORD")
    return "".join(password.split()) if is_gmail(setting("SMTP_USER")) else password  # Google shows it in groups of four


def _host() -> str:
    return setting("SMTP_HOST") or ("smtp.gmail.com" if is_gmail(setting("SMTP_USER")) and _password() else "")


def configured() -> bool:
    return bool(_host())


def public_url() -> str:
    """Address used in emailed links. Never taken from the request, which a sender can forge."""
    vercel = os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
    return (os.getenv("PUBLIC_URL") or (f"https://{vercel}" if vercel else "http://localhost:8000")).rstrip("/")


def send(to: str, subject: str, body: str, html: str | None = None) -> None:
    if not configured():
        log.warning("Email is not set up (run python -m scripts.setup_mail). Not sent to %s: %s\n%s", to, subject, body)
        return
    user = setting("SMTP_USER")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = setting("MAIL_FROM") or formataddr(("Budget Buddy", user)), to, subject
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    host, port, tls = _host(), int(setting("SMTP_PORT") or 587), ssl.create_default_context()
    with (smtplib.SMTP_SSL(host, port, timeout=15, context=tls) if port == 465 else smtplib.SMTP(host, port, timeout=15)) as s:
        if port != 465:
            s.starttls(context=tls)
        if user:
            s.login(user, _password())
        s.send_message(msg, to_addrs=[to])


def page(title: str, lines: list[str], button: tuple[str, str], foot: str) -> str:
    """The HTML version of an email. Everything is escaped, because some of it comes from users and receipts."""
    esc, (label, link) = markup.escape, button
    items = "".join(f'<li style="margin:0 0 8px">{esc(x)}</li>' for x in lines)
    return (f'<div style="font-family:system-ui,sans-serif;max-width:560px;margin:auto;padding:24px;color:#14201e">'
            f'<h1 style="font-size:20px;margin:0 0 16px">{esc(title)}</h1><ul style="padding-left:20px;line-height:1.5">{items}</ul>'
            f'<p><a href="{esc(link)}" style="display:inline-block;background:#2b3fd0;color:#fff;padding:10px 18px;border-radius:999px;text-decoration:none">{esc(label)}</a></p>'
            f'<p style="font-size:12px;color:#4c5a56">{esc(foot)}</p></div>')


def try_send(to: str, subject: str, body: str, html: str | None = None) -> bool:
    try:
        send(*(to, subject, body) if html is None else (to, subject, body, html))
        return True
    except (OSError, smtplib.SMTPException, ValueError) as e:
        log.error("Could not send email to %s: %s", to, e)
        return False


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    if not configured():
        sys.exit("Email is not set up. Run: python -m scripts.setup_mail")
    send(sys.argv[1], "Budget Buddy test", "Email from Budget Buddy is working.")
    print("Sent.")
