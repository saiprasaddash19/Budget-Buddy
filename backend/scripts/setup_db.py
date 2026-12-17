"""Connects the app to your Supabase database.

Asks for the connection string, creates the tables and writes DATABASE_URL to backend/.env.
If the app used MySQL before, its data is copied over, and the MySQL database is left as it is.
The demo account is not copied, because everyone knows its password.

In Supabase, open your project, click Connect and copy the "Transaction pooler" string.

Usage (from the backend/ folder):
    python -m scripts.setup_db
"""

import getpass
import re
import shutil
import sys
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import Engine, create_engine, delete, func, insert, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from app.db import Base, User, connect, prepare
from scripts.seed import EMAIL as DEMO

ENV = Path(__file__).resolve().parents[1] / ".env"


def save_url(env: Path, url: str) -> None:
    """Write DATABASE_URL, keeping an old one as a comment."""
    if not env.exists():
        shutil.copy(env.with_name(".env.example"), env)
    lines = []
    for x in env.read_text(encoding="utf-8").splitlines():
        if re.match(r"#\s*DATABASE_URL=", x) or x.strip() == f"DATABASE_URL={url}":
            continue
        lines.append(f"# Before: {x}" if x.startswith("DATABASE_URL=") else x)
    env.write_text("\n".join([*lines, f"DATABASE_URL={url}"]) + "\n", encoding="utf-8")


def copy(old: Engine, new: Engine) -> dict[str, int]:
    """Copy every table, all or nothing. Returns the number of rows of each."""
    counts = {}
    have = inspect(old)
    with old.connect() as a, new.begin() as b:
        for t in Base.metadata.sorted_tables:
            if not have.has_table(t.name):
                continue
            there = {c["name"] for c in have.get_columns(t.name)}
            columns = [c for c in t.columns if c.name in there]
            rows = a.execution_options(stream_results=True).execute(select(*columns)).mappings()
            while part := rows.fetchmany(20):  # few at a time, because of the photos
                b.execute(insert(t), [dict(r) for r in part])
            n, m = (c.scalar(select(func.count()).select_from(t)) for c in (a, b))
            if n != m:
                raise RuntimeError(f"{t.name}: {n} rows before, {m} after")
            counts[t.name] = n
            if "id" in t.columns and new.dialect.name == "postgresql":  # new rows go on after the copied ones
                b.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), (SELECT coalesce(max(id), 1) FROM {t.name}))"))
        b.execute(delete(User).where(User.email == DEMO))
    return counts


def main() -> None:
    print('In Supabase: open your project, click Connect, copy the "Transaction pooler" string and paste it here.')
    try:
        url = make_url(input("Connection string: ").strip())
    except ArgumentError:
        sys.exit("That is not a connection string. It starts with postgresql://")
    if not url.drivername.startswith("postgres"):
        sys.exit("That is not a connection string. It starts with postgresql://")
    # Shown as [YOUR-PASSWORD]. Also asks when only part of that was replaced and a bracket is left.
    if not url.password or url.password.startswith("[") or url.password.endswith("]"):
        url = url.set(password=getpass.getpass("Database password (nothing shows as you type): "))
    address = url.render_as_string(hide_password=False)
    new = connect(address)
    try:
        prepare(new)
        with new.connect() as c:
            used = c.scalar(select(func.count()).select_from(User))
    except SQLAlchemyError as e:
        sys.exit(f"Could not use that database: {getattr(e, 'orig', e)}")

    before = dotenv_values(ENV).get("DATABASE_URL") if ENV.exists() else None
    if before and before.startswith("mysql"):
        if used:
            print("There are accounts in this database already, so nothing is copied from MySQL.")
        else:
            try:
                counts = copy(create_engine(before), new)
            except ModuleNotFoundError:
                sys.exit("To copy your data from MySQL, run this first: pip install pymysql cryptography")
            except (SQLAlchemyError, RuntimeError) as e:
                sys.exit(f"Nothing was copied or changed. {getattr(e, 'orig', e)}")
            print("Copied from MySQL: " + ", ".join(f"{n} {t}" for t, n in counts.items() if n))
            print(f"The demo account ({DEMO}) and its data were left out.")
    save_url(ENV, address)
    print("Done. backend/.env now points to Supabase. Restart the server to use it.")


if __name__ == "__main__":
    main()
