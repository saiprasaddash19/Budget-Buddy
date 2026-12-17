"""Outgoing email over SMTP, configured by the SMTP_* settings in backend/.env.

Without SMTP_HOST nothing is sent: the message is written to the server log, so
password reset can still be used while developing.

Check your settings (from the backend/ folder):
    python -m app.mail you@example.com
"""

import logging
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage

from dotenv import load_dotenv

from .db import ENV_FILE

load_dotenv(ENV_FILE)
log = logging.getLogger("uvicorn.error")


def configured() -> bool:
    return bool(os.getenv("SMTP_HOST"))


def public_url() -> str:
    """Address used in emailed links. Never taken from the request, which a sender can forge."""
    vercel = os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
    return (os.getenv("PUBLIC_URL") or (f"https://{vercel}" if vercel else "http://localhost:8000")).rstrip("/")


def send(to: str, subject: str, body: str) -> None:
    if not configured():
        log.warning("Email is not set up (SMTP_HOST in backend/.env). Not sent to %s: %s\n%s", to, subject, body)
        return
    user = os.getenv("SMTP_USER", "")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = os.getenv("MAIL_FROM") or user, to, subject
    msg.set_content(body)
    host, port, tls = os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), ssl.create_default_context()
    with (smtplib.SMTP_SSL(host, port, timeout=15, context=tls) if port == 465 else smtplib.SMTP(host, port, timeout=15)) as s:
        if port != 465:
            s.starttls(context=tls)
        if user:
            s.login(user, os.getenv("SMTP_PASSWORD", ""))
        s.send_message(msg, to_addrs=[to])


def try_send(to: str, subject: str, body: str) -> bool:
    try:
        send(to, subject, body)
        return True
    except (OSError, smtplib.SMTPException, ValueError) as e:
        log.error("Could not send email to %s: %s", to, e)
        return False


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    if not configured():
        sys.exit("SMTP_HOST is not set in backend/.env")
    send(sys.argv[1], "Budget Buddy test", "Email from Budget Buddy is working.")
    print("Sent.")
