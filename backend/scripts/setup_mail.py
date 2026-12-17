"""Lets the site send email from a Gmail address: password reset links and bill reminders.

Asks for the address and an app password, sends a test email to that address and, if that works,
writes SMTP_USER and SMTP_PASSWORD to backend/.env.

Usage (from the backend/ folder):
    python -m scripts.setup_mail
"""

import getpass
import os
import re
import shutil
import smtplib
import sys
from pathlib import Path

from app import mail
from app.db import ENV_FILE

PAGE = "https://myaccount.google.com/apppasswords"


def save(env: Path, values: dict[str, str]) -> None:
    """Write the settings, replacing earlier ones."""
    if not env.exists():
        shutil.copy(env.with_name(".env.example"), env)
    old = re.compile(rf"#?\s*({'|'.join(values)})=")
    lines = [x for x in env.read_text(encoding="utf-8").splitlines() if not old.match(x)]
    env.write_text("\n".join(lines + [f"{k}={v}" for k, v in values.items()]) + "\n", encoding="utf-8")


def main() -> None:
    user = input("Gmail address the site should send from: ").strip().lower()
    if not mail.is_gmail(user):
        sys.exit("That is not a Gmail address. For another provider, fill in the SMTP_ settings in backend/.env yourself.")
    print(f"Now the app password, 16 letters from {PAGE}")
    password = "".join(getpass.getpass("App password (nothing shows as you type or paste): ").split())
    if not re.fullmatch("[a-zA-Z]{16}", password):
        sys.exit(f"That is not an app password. It has 16 letters and is not your normal password. Get one at {PAGE}")
    os.environ.update(SMTP_USER=user, SMTP_PASSWORD=password, SMTP_HOST="", SMTP_PORT="", MAIL_FROM="")
    print("Sending a test email...")
    try:
        mail.send(user, "Budget Buddy can send email", "This worked. Budget Buddy can now send password reset links.")
    except smtplib.SMTPAuthenticationError:
        sys.exit("Gmail did not accept that address and app password. Nothing was saved. Check both and try again.")
    except (OSError, smtplib.SMTPException) as e:
        sys.exit(f"The email could not be sent, and nothing was saved. {e}")
    save(ENV_FILE, {"SMTP_USER": user, "SMTP_PASSWORD": password})
    print(f"Done. A test email is on its way to {user}, and the settings are in backend/.env.")
    print("For the site on Vercel, add SMTP_USER and SMTP_PASSWORD there too, then redeploy.")


if __name__ == "__main__":
    main()
