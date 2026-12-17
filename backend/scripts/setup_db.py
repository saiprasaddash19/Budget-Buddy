"""One-time MySQL setup: creates the database and an app-only MySQL user.

Asks for your MySQL root password (used once, never saved), then writes the new
user's DATABASE_URL to backend/.env. Safe to run again: existing data is kept and
the app user gets a fresh password.

Usage (from the backend/ folder):
    python -m scripts.setup_db [--user root] [--host 127.0.0.1] [--port 3306]
"""

import argparse
import getpass
import os
import re
import secrets
import shutil
import sys
from pathlib import Path

import pymysql

BACKEND = Path(__file__).resolve().parents[1]
DATABASE, APP_USER = "receipt_desk", "receipt_app"


def save_url(env: Path, url: str) -> None:
    if not env.exists():
        shutil.copy(BACKEND / ".env.example", env)
    lines = [x for x in env.read_text(encoding="utf-8").splitlines() if not re.match(r"#?\s*DATABASE_URL=", x)]
    env.write_text("\n".join([*lines, f"DATABASE_URL={url}"]) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None, env: Path = BACKEND / ".env") -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default="root")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=3306)
    a = ap.parse_args(argv)

    admin_pw = os.getenv("MYSQL_ADMIN_PASSWORD")
    if admin_pw is None:
        admin_pw = getpass.getpass(f"MySQL password for {a.user} (nothing shows as you type): ")
    try:
        conn = pymysql.connect(host=a.host, port=a.port, user=a.user, password=admin_pw, connect_timeout=5)
    except pymysql.err.OperationalError as e:
        sys.exit(f"Could not connect to MySQL: {e.args[-1]}")

    app_pw = secrets.token_urlsafe(24) + "aA1!"  # the suffix satisfies MySQL's password policy
    # The app's own account can only touch its own database. MySQL reports local
    # connections as either name, depending on how the server resolves hosts.
    hosts = ["localhost", "127.0.0.1"] if a.host in ("localhost", "127.0.0.1") else ["%"]
    with conn, conn.cursor() as c:
        c.execute(f"CREATE DATABASE IF NOT EXISTS {DATABASE} CHARACTER SET utf8mb4")
        for h in hosts:
            c.execute(f"CREATE USER IF NOT EXISTS '{APP_USER}'@'{h}' IDENTIFIED BY %s", (app_pw,))
            c.execute(f"ALTER USER '{APP_USER}'@'{h}' IDENTIFIED BY %s", (app_pw,))
            c.execute(f"GRANT ALL PRIVILEGES ON {DATABASE}.* TO '{APP_USER}'@'{h}'")
    save_url(env, f"mysql+pymysql://{APP_USER}:{app_pw}@{a.host}:{a.port}/{DATABASE}?charset=utf8mb4")
    print(f"Database '{DATABASE}' is ready and {env} has been updated.")
    print("Next: python -m scripts.seed   (optional sample data)")


if __name__ == "__main__":
    main()
