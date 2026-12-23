"""Database models and connection. Postgres on Supabase; the tests use SQLite.

DATABASE_URL comes from backend/.env, which `python -m scripts.setup_db` writes.
Tables and any missing columns are created on first use.
"""

import datetime as dt
import json
import logging
import os
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from dotenv import load_dotenv
from sqlalchemy import Date, ForeignKey, LargeBinary, Numeric, String, Text, create_engine, event, false, inspect, select, text, true, update
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship
from sqlalchemy.schema import CreateColumn

from .hosting import setting

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class DatabaseNotConfigured(Exception):
    pass


def utcnow() -> dt.datetime:
    """Naive UTC, because the columns hold no time zone."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    # Whether the link sent to the address was opened; reminders and summaries go only to confirmed ones.
    # New accounts start without it. Accounts from before this was asked count as confirmed.
    email_verified: Mapped[bool] = mapped_column(default=False, server_default=true())
    remind_when: Mapped[str] = mapped_column(String(10), default="new")
    remind_last: Mapped[str] = mapped_column(String(40), default="")
    email_reminders: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Totals, budgets, bills and goals are in this currency.
    currency: Mapped[str] = mapped_column(String(8), default="₹", server_default="₹")
    # Exchange rates are in exchange_rates (read rate_map, change with set_rates). This column held them as JSON
    # before; migrate() moves them and empties it. Kept, so an older version still starts.
    old_rates: Mapped[str | None] = mapped_column("rates", String(1000))
    timezone: Mapped[str | None] = mapped_column(String(64))  # the browser's, such as Asia/Kolkata; see today_for()
    # Id of the household's owner, also set on the owner. Empty when not sharing. See account.py.
    household_id: Mapped[int | None]
    # Whether going over a budget takes the difference off the next month. See carried() in receipts.py.
    carry_over: Mapped[bool] = mapped_column(default=True, server_default=true())
    # More emails (see reminders.py and summary.py), and what was sent already.
    email_budgets: Mapped[bool] = mapped_column(default=False, server_default=false())
    email_summary: Mapped[bool] = mapped_column(default=False, server_default=false())
    summary_month: Mapped[str | None] = mapped_column(String(7))  # the last month whose summary was emailed
    email_weekly: Mapped[bool] = mapped_column(default=False, server_default=false())
    week_mail: Mapped[str | None] = mapped_column(String(10))  # the Monday up to which weeks were emailed
    manual_mail: Mapped[str | None] = mapped_column(String(16))  # "date:count" of summaries asked for by hand
    # Exchange rates fetched every day (rates.py), and the day they were last fetched.
    auto_rates: Mapped[bool] = mapped_column(default=False, server_default=false())
    rates_on: Mapped[str | None] = mapped_column(String(10))
    invest_percent: Mapped[float] = mapped_column(default=0.0, server_default="0")  # share of income; see investments.py
    # The daily coin (coins.py): what is left to spend, the last day one was collected and how many days in a row.
    coins: Mapped[int] = mapped_column(default=0, server_default="0")
    coin_day: Mapped[str | None] = mapped_column(String(10))
    coin_run: Mapped[int] = mapped_column(default=0, server_default="0")
    looks: Mapped[str] = mapped_column(String(100), default="", server_default="")  # colours bought, comma-separated
    look: Mapped[str] = mapped_column(String(20), default="", server_default="")  # the one in use
    recovery_hash: Mapped[str | None] = mapped_column(String(64))  # a code that sets a new password without email
    no_spend_target: Mapped[int | None]  # days without spending aimed for each month; see streaks.py
    nudge_email: Mapped[bool] = mapped_column(default=False, server_default=false())  # "add your spending" by email
    nudged_at: Mapped[dt.datetime | None]  # the last such reminder; see nudges.py
    busy_until: Mapped[dt.datetime | None]  # set while Buddy is answering; see _Lock in assistant.py
    rate_rows: Mapped[list["ExchangeRate"]] = relationship(cascade="all, delete-orphan", passive_deletes=True, order_by="ExchangeRate.currency")

    @property
    def rate_map(self) -> dict[str, float]:
        """What one unit of each other currency is worth in the user's own."""
        return {r.currency: r.rate for r in self.rate_rows}

    def set_rates(self, rates: dict[str, float]) -> None:
        """Replace the exchange rates, changing rows in place. The user's own currency never has one."""
        rates = {c: float(v) for c, v in rates.items() if c != self.currency}
        have = {r.currency: r for r in self.rate_rows}
        for c, row in have.items():
            if c not in rates:
                self.rate_rows.remove(row)
        for c, v in rates.items():
            if c in have:
                have[c].rate = v
            else:
                self.rate_rows.append(ExchangeRate(currency=c, rate=v))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class LoginSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[dt.datetime]


class PasswordReset(Base):
    __tablename__ = "password_resets"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[dt.datetime]


class EmailLink(Base):
    """A link that confirms an address: the account's own, or the new one when it is being changed.
    Not in password_resets, so that a link can never do the other one's job."""

    __tablename__ = "email_links"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(255))
    expires_at: Mapped[dt.datetime]


class Invite(Base):
    __tablename__ = "invites"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    household_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[dt.datetime]


class Attempt(Base):
    """Recent failed sign-ins and reset requests, used to slow down guessing."""

    __tablename__ = "attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    who: Mapped[str] = mapped_column(String(64), index=True)
    at: Mapped[dt.datetime] = mapped_column(default=utcnow, index=True)


class Receipt(Base):
    __tablename__ = "receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    date: Mapped[dt.date | None] = mapped_column(Date)
    vendor: Mapped[str] = mapped_column(String(200), default="")
    total: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    tax: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(8), default="₹")
    category: Mapped[str] = mapped_column(String(30), default="Other")
    payment: Mapped[str] = mapped_column(String(10), default="")
    confidence: Mapped[float] = mapped_column(default=0.0)
    reviewed: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    items: Mapped[str | None] = mapped_column(Text)  # JSON list of lines
    # Tags are in receipt_tags; the tags property reads and writes them as "a,b". This column held them
    # comma-separated before; migrate() moves them and empties it.
    old_tags: Mapped[str] = mapped_column("tags", String(400), default="", server_default="")
    unsure: Mapped[str] = mapped_column(String(60), default="", server_default="")  # fields that were hard to read, comma-separated
    keep_until: Mapped[dt.date | None] = mapped_column(Date)  # end of the warranty or of the time to return it
    splits: Mapped[str | None] = mapped_column(Text)  # JSON list of what others owe: name, amount, paid
    deleted_at: Mapped[dt.datetime | None]  # set while the receipt is in the trash
    image_type: Mapped[str | None] = mapped_column(String(20))
    # Deferred so listing receipts never pulls the photos.
    image: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    tag_rows: Mapped[list["ReceiptTag"]] = relationship(order_by="ReceiptTag.position", cascade="all, delete-orphan", passive_deletes=True, lazy="selectin")

    @property
    def tags(self) -> str:
        return ",".join(t.tag for t in self.tag_rows)

    @tags.setter
    def tags(self, value: str) -> None:
        """Rows are changed in place, so saving the same tags again never clashes with itself."""
        names, rows = [t.strip() for t in (value or "").split(",") if t.strip()], self.tag_rows
        for n, name in enumerate(names):
            if n < len(rows):
                rows[n].tag = name
            else:
                rows.append(ReceiptTag(position=n, tag=name))
        del rows[len(names):]


class ReceiptTag(Base):
    """One tag of a receipt, in the order they were given."""

    __tablename__ = "receipt_tags"
    receipt_id: Mapped[int] = mapped_column(ForeignKey("receipts.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    tag: Mapped[str] = mapped_column(String(30), index=True)


class ExchangeRate(Base):
    """What one unit of another currency is worth in the user's own."""

    __tablename__ = "exchange_rates"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    currency: Mapped[str] = mapped_column(String(8), primary_key=True)
    rate: Mapped[float]


class BudgetMail(Base):
    """The highest alert (80 or 100) emailed for a budget in a month, so each is sent once. See reminders.py."""

    __tablename__ = "budget_mails"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    budget: Mapped[str] = mapped_column(String(50), primary_key=True)  # such as "category:Food"
    level: Mapped[int]


class RateLimit(Base):
    """Requests counted per visitor and time slot. See middleware.py."""

    __tablename__ = "rate_limits"
    bucket: Mapped[str] = mapped_column(String(120), primary_key=True)
    slot: Mapped[int] = mapped_column(primary_key=True)
    hits: Mapped[int]
    until: Mapped[int] = mapped_column(index=True)  # when the slot ends, in seconds since 1970


class Budget(Base):
    __tablename__ = "budgets"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    payment: Mapped[str] = mapped_column(String(10), primary_key=True)
    monthly_limit: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    since: Mapped[str | None] = mapped_column(String(7))  # month it was first set; empty for budgets from before this was kept
    # The last alert shown, so each level fires once per month.
    alert_month: Mapped[str | None] = mapped_column(String(7))
    alert_level: Mapped[int | None]


class CategoryBudget(Base):
    __tablename__ = "category_budgets"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    category: Mapped[str] = mapped_column(String(30), primary_key=True)
    monthly_limit: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    since: Mapped[str | None] = mapped_column(String(7))
    alert_month: Mapped[str | None] = mapped_column(String(7))
    alert_level: Mapped[int | None]


class Bill(Base):
    __tablename__ = "bills"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    category: Mapped[str] = mapped_column(String(30), default="Other")
    payment: Mapped[str] = mapped_column(String(10), default="")
    due_day: Mapped[int]
    # The last month paid and its receipt. Read them through paid_for.
    paid_month: Mapped[str | None] = mapped_column(String(7))
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("receipts.id", ondelete="SET NULL"))
    reminded: Mapped[str | None] = mapped_column(String(16))  # last email sent, such as "2026-12:soon"
    receipt: Mapped[Receipt | None] = relationship(lazy="joined")

    @property
    def paid_for(self) -> str | None:
        """The last month paid. A receipt in the trash doesn't count, until it is restored."""
        return self.paid_month if self.receipt and not self.receipt.deleted_at else None


class Goal(Base):
    __tablename__ = "goals"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str | None] = mapped_column(String(20))  # see TYPES in goals.py; empty for goals from before
    target: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    due: Mapped[dt.date | None] = mapped_column(Date)
    entries: Mapped[list["GoalEntry"]] = relationship(
        order_by="GoalEntry.date.desc(), GoalEntry.id.desc()", cascade="all, delete-orphan", passive_deletes=True
    )


class GoalEntry(Base):
    """Money put towards a goal, or taken out when the amount is negative."""

    __tablename__ = "goal_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    date: Mapped[dt.date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))


class Investment(Base):
    """Money the user says they invested."""

    __tablename__ = "investments"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    date: Mapped[dt.date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    kind: Mapped[str] = mapped_column(String(30), default="Other")
    note: Mapped[str] = mapped_column(String(100), default="")


class PushDevice(Base):
    """A browser that asked for notifications. See nudges.py."""

    __tablename__ = "push_devices"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # hash of the endpoint
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(String(1000))
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class AppKey(Base):
    """Keys the server makes for itself, such as the one that signs notifications."""

    __tablename__ = "app_keys"
    name: Mapped[str] = mapped_column(String(30), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))


class Income(Base):
    """Money coming in, such as a salary. month is empty when it comes every month."""

    __tablename__ = "incomes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    month: Mapped[str | None] = mapped_column(String(7))


class YearPlan(Base):
    """Answers to the quiz and a budget for each of 12 months. Without answers the quiz was skipped. See year.py."""

    __tablename__ = "year_plans"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    answers: Mapped[str | None] = mapped_column(Text)  # JSON, as in Quiz
    months: Mapped[str | None] = mapped_column(Text)  # JSON list of month, vacation, budget


class LearnedModel(Base):
    """What persona.py has learned from everyone together. Holds nothing about a single person."""

    __tablename__ = "models"
    name: Mapped[str] = mapped_column(String(30), primary_key=True)
    params: Mapped[str] = mapped_column(Text)  # JSON
    people: Mapped[int]
    learned_at: Mapped[dt.datetime]


class ChatMessage(Base):
    """The user's conversation with Buddy. Rows are only ever added, because Gemini needs its
    own earlier steps back unchanged. See assistant.py."""

    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)  # JSON list of steps, as sent to Gemini
    shown: Mapped[str] = mapped_column(Text)  # JSON, as shown on the page


class ChatFile(Base):
    __tablename__ = "chat_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    media_type: Mapped[str] = mapped_column(String(20))
    size: Mapped[int]
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


def shared_ids(user: User):
    """Ids of everyone whose receipts and bills this user can see, for use with in_()."""
    if not user.household_id:
        return [user.id]
    return select(User.id).where(User.household_id == user.household_id)


def add_missing_columns(engine) -> None:
    """Bring tables from an older version up to date. Only ever adds columns, so every
    new column must be nullable or have a server_default."""
    have = inspect(engine)
    with engine.begin() as c:
        for table in Base.metadata.sorted_tables:
            names = {x["name"] for x in have.get_columns(table.name)}
            for col in table.columns:
                if col.name not in names:
                    c.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {CreateColumn(col).compile(dialect=engine.dialect)}"))


def lock_tables(engine) -> None:
    """Supabase offers the tables to the internet through an API of its own. This shuts everyone
    out of it. The app isn't affected, because it connects as the owner of the tables."""
    with engine.begin() as c:
        still_open = set(c.scalars(text("SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' AND NOT relrowsecurity")))
        roles = list(c.scalars(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")))
        for table in still_open & set(Base.metadata.tables):
            c.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            for role in roles:
                c.execute(text(f"REVOKE ALL ON TABLE {table} FROM {role}"))


class _Cursor(psycopg.Cursor):
    """Sends many rows one by one. psycopg would use a pipeline, which Supabase's pooler can't handle."""

    _many: int | None = None

    def execute(self, *args, **kw):
        self._many = None
        return super().execute(*args, **kw)

    def executemany(self, query, params_seq, *, returning=False):
        done = 0
        for params in params_seq:
            self.execute(query, params)
            done += self.rowcount
        self._many = done

    @property
    def rowcount(self) -> int:
        return super().rowcount if self._many is None else self._many


def connect(url: str | URL) -> Engine:
    """An engine for an address as Supabase shows it. Doesn't connect yet."""
    u, args = make_url(url), {}
    if u.drivername.split("+")[0] in ("postgres", "postgresql"):
        # The query part is dropped, because Vercel's integration adds settings only other libraries know.
        u = u.set(drivername="postgresql+psycopg", query={})
        # Supabase's pooler for servers such as Vercel can't handle prepared statements.
        args = {"connect_timeout": 10, "prepare_threshold": None, "cursor_factory": _Cursor}
        if u.host not in ("localhost", "127.0.0.1"):
            args["sslmode"] = "require"
    if u.drivername.startswith("sqlite"):  # used by the tests; ignores foreign keys unless told otherwise
        engine = create_engine(u)
        event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
        return engine
    # Few connections, because every copy of the server on Vercel has its own.
    return create_engine(u, pool_size=3, max_overflow=7, pool_pre_ping=True, pool_recycle=280, connect_args=args)


def migrate(engine: Engine) -> None:
    """Move data from older versions into the tables that replaced their columns, and add indexes.
    Safe to run again and again: moved data is emptied in the same transaction. A failure (say, two
    servers starting at once) is logged and tried again at the next start, and never stops this one."""
    try:
        with Session(engine) as s:
            # A server still on the older version may have written the old columns after the last move,
            # for receipts and users that already have rows here: those are kept, the rest added after them.
            old = s.execute(select(Receipt.id, Receipt.old_tags).where(Receipt.old_tags != "")).all()
            if old:
                have: dict[int, list[str]] = {}
                for rid, tag in s.execute(select(ReceiptTag.receipt_id, ReceiptTag.tag).order_by(ReceiptTag.receipt_id, ReceiptTag.position)):
                    have.setdefault(rid, []).append(tag)
                for rid, tags in old:
                    kept = have.get(rid, [])
                    names = [t for t in dict.fromkeys(t.strip()[:30] for t in tags.split(",") if t.strip()) if t not in kept]
                    s.add_all(ReceiptTag(receipt_id=rid, position=len(kept) + n, tag=t) for n, t in enumerate(names))
                s.execute(update(Receipt).where(Receipt.old_tags != "").values(old_tags=""))
            old = s.execute(select(User.id, User.currency, User.old_rates).where(User.old_rates.is_not(None))).all()
            if old:
                set_already = {(u, c) for u, c in s.execute(select(ExchangeRate.user_id, ExchangeRate.currency))}
                for uid, home, raw in old:
                    try:
                        rates = json.loads(raw)
                    except ValueError:
                        rates = {}
                    s.add_all(ExchangeRate(user_id=uid, currency=c, rate=float(v)) for c, v in (rates.items() if isinstance(rates, dict) else [])
                              if isinstance(c, str) and 0 < len(c) <= 8 and c != home and (uid, c) not in set_already
                              and isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= 1_000_000)
                s.execute(update(User).where(User.old_rates.is_not(None)).values(old_rates=None))
            # Every page asks for a user's receipts of a month.
            s.execute(text("CREATE INDEX IF NOT EXISTS ix_receipts_user_date ON receipts (user_id, date)"))
            s.commit()
    except Exception:
        logging.getLogger("uvicorn.error").exception("Moving data to the new tables failed; trying again at the next start")


def prepare(engine: Engine) -> None:
    """Create or update the tables."""
    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    migrate(engine)
    if engine.dialect.name == "postgresql":
        lock_tables(engine)


def today_for(user: "User | None") -> dt.date:
    """Today where the user is. The server can be on another clock: Vercel's is UTC, so before 5:30 in
    the morning in India it would still be yesterday, and on the 1st still last month."""
    if user is not None and user.timezone:
        try:
            return dt.datetime.now(ZoneInfo(user.timezone)).date()
        except (ZoneInfoNotFoundError, ValueError, OSError):  # a zone this server's data doesn't have
            pass
    return dt.date.today()


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    load_dotenv(ENV_FILE)  # read here, so a running server notices setup_db without a restart
    url = setting("DATABASE_URL") or setting("POSTGRES_URL")  # the second is filled in by Supabase's Vercel integration
    if not url:
        raise DatabaseNotConfigured("DATABASE_URL is not set. Run: python -m scripts.setup_db")
    try:
        engine = connect(url)
    except (ArgumentError, ValueError):  # the original message could show the password
        raise DatabaseNotConfigured("DATABASE_URL is not a database address. It should start with postgresql://") from None
    prepare(engine)  # only cached if this succeeds, so the app recovers once the database is back
    return engine


def get_db():
    with Session(get_engine()) as db:
        yield db
