"""The daily jobs: emails about monthly bills (one when a bill is nearly due and one if it becomes
overdue), about budgets reaching 80% and 100%, a summary of the month before on the first day of
a month, last week every Monday, and fresh exchange rates for those who asked for them.

A background thread runs them. On Vercel, where threads don't go on between requests, the daily
job in vercel.json calls /api/cron/reminders instead."""

import calendar
import datetime as dt
import logging
import os
import secrets
import threading
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import mail, nudges, rates, summary
from .db import Bill, BudgetMail, User, get_engine
from .money import money
from .receipts import budget_use
from .hosting import ON_VERCEL

SOON_DAYS = 3  # same as urgent() in app.js
FIRST_HOUR = 8  # nothing is sent before 8 in the morning, server time
CHECK_SECONDS = 30 * 60
log = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/api")


def stage(b: Bill, today: dt.date) -> tuple[str, str] | None:
    """Return (stage, wording) if the bill needs attention today."""
    month = today.strftime("%Y-%m")
    if b.paid_for == month:
        return None
    # Day 31 means the last day in shorter months.
    days = min(b.due_day, calendar.monthrange(today.year, today.month)[1]) - today.day
    if days > SOON_DAYS:
        return None
    if days < 0:
        return f"{month}:late", f"overdue by {-days} day{'' if days == -1 else 's'}"
    return f"{month}:soon", "due today" if days == 0 else "due tomorrow" if days == 1 else f"due in {days} days"


def send_due(db: Session, today: dt.date) -> int:
    """Email everyone who asked for reminders. Returns how many emails were sent."""
    sent = 0
    households: dict[tuple, list[User]] = {}
    for u in db.scalars(select(User).order_by(User.id)):
        households.setdefault(("shared", u.household_id) if u.household_id else ("own", u.id), []).append(u)
    for people in households.values():
        readers = [u for u in people if u.email_reminders and u.email_verified]
        if not readers:
            continue
        # Locked, so a second server process can't send the same reminder.
        bills = db.scalars(
            select(Bill).where(Bill.user_id.in_([u.id for u in people])).order_by(Bill.due_day).with_for_update(of=Bill)
        ).all()
        due = [(b, *s) for b in bills if (s := stage(b, today)) and b.reminded != s[0]]
        if due:
            lines = [f"- {b.name}: {text}" + ("" if b.amount is None else f", {b.amount:,.2f}") for b, _, text in due]
            subject = f"{due[0][0].name} is {due[0][2]}" if len(due) == 1 else f"{len(due)} bills need your attention"
            body = "\n".join([*lines, "", f"Open Budget Buddy: {mail.public_url()}",
                              "You can turn these emails off on the Account page."])
            page = mail.page(subject, [x[2:] for x in lines], ("Open Budget Buddy", mail.public_url()), "You can turn these emails off on the Account page.")
            delivered = sum(mail.try_send(u.email, subject, body, page) for u in readers)
            sent += delivered
            if delivered:
                for b, mark, _ in due:
                    b.reminded = mark
        db.commit()
    return sent


def send_budget_alerts(db: Session, today: dt.date) -> int:
    """Email when a budget reaches 80% or 100% of this month's limit, once for each level."""
    month, sent = f"{today:%Y-%m}", 0
    left_days = calendar.monthrange(today.year, today.month)[1] - today.day + 1
    db.execute(delete(BudgetMail).where(BudgetMail.month < month))  # only this month's are needed
    for u in db.scalars(select(User).where(User.email_budgets, User.email_verified).order_by(User.id).with_for_update()).all():
        done = {m.budget: m for m in db.scalars(select(BudgetMail).where(BudgetMail.user_id == u.id, BudgetMail.month == month))}
        news = []
        for b in budget_use(db, u, today):
            used = b["spent"].total / b["limit"] * 100 if b["limit"] > 0 else 100
            level, key = 100 if used >= 100 else 80 if used >= 80 else 0, f"{b['kind']}:{b['name']}"
            if level > (done[key].level if key in done else 0):
                news.append((key, level, f"- {b['name']}: " + (f"over by {money(u.currency, b['spent'].total - b['limit'])}" if used > 100 else
                             f"{used:.0f}% used, {money(u.currency, b['limit'] - b['spent'].total)} left for {left_days} day{'' if left_days == 1 else 's'}")))
        if not news:
            continue
        subject = f"Your {news[0][0].split(':', 1)[1]} budget is {'used up' if news[0][1] == 100 else 'at 80%'}" if len(news) == 1 else f"{len(news)} budgets need a look"
        body = "\n".join([*(n[2] for n in news), "", f"Open Budget Buddy: {mail.public_url()}", "You can turn these emails off on the Account page."])
        page = mail.page(subject, [n[2][2:] for n in news], ("Open Budget Buddy", mail.public_url()), "You can turn these emails off on the Account page.")
        if mail.try_send(u.email, subject, body, page):
            sent += 1
            for key, level, _ in news:
                if key in done:
                    done[key].level = level
                else:
                    db.add(BudgetMail(user_id=u.id, month=month, budget=key[:50], level=level))
    db.commit()
    return sent


def send_summaries(db: Session, today: dt.date) -> int:
    """On the first days of a month, the month before in a few lines, once."""
    month, sent = summary.previous(f"{today:%Y-%m}"), 0
    for u in db.scalars(select(User).where(User.email_summary, User.email_verified).order_by(User.id).with_for_update()).all():
        if u.summary_month and u.summary_month >= month:
            continue
        # Nothing to say for a month without receipts, such as the one before the account was made.
        if any_receipts := bool(summary.receipts_in(db, u, month)):
            if not summary.send(u, summary.build(db, u, month, today)):
                continue  # tried again tomorrow
            sent += 1
        u.summary_month = month
    db.commit()
    return sent


def send_weekly(db: Session, today: dt.date) -> int:
    """Last week in a few lines, once each week: on Monday, or the first day after it that works."""
    monday, sent = today - dt.timedelta(days=today.weekday()), 0
    for u in db.scalars(select(User).where(User.email_weekly, User.email_verified).order_by(User.id).with_for_update()).all():
        if u.week_mail and u.week_mail >= f"{monday}":
            continue
        news = summary.week(db, u, monday)
        if news:
            if not summary.send(u, news):
                continue  # tried again tomorrow
            sent += 1
        u.week_mail = f"{monday}"
    db.commit()
    return sent


def daily(db: Session, today: dt.date) -> dict:
    """Everything the daily job does. Without email only the exchange rates are fetched."""
    out = {"sent": 0, "rates": rates.refresh_all(db, today)}
    if mail.configured():
        out["bills"], out["budgets"], out["summaries"] = send_due(db, today), send_budget_alerts(db, today), send_summaries(db, today)
        out["weekly"] = send_weekly(db, today)
        out["sent"] = out["bills"] + out["budgets"] + out["summaries"] + out["weekly"]
    return out


def _loop(stop: threading.Event) -> None:
    while not stop.wait(CHECK_SECONDS if _loop.started else 20):
        _loop.started = True
        now = dt.datetime.now()
        if now.hour < FIRST_HOUR:
            continue
        try:
            with Session(get_engine()) as db:
                daily(db, now.date())
                if now.hour in nudges.LOCAL_HOURS:
                    nudges.send_nudges(db)
        except Exception:  # keep the loop alive; the next round tries again
            log.exception("The daily jobs failed")


_loop.started = False


def start() -> threading.Event:
    """Run in the background until the returned event is set."""
    stop = threading.Event()
    if ON_VERCEL:
        return stop
    threading.Thread(target=_loop, args=(stop,), daemon=True, name="bill-reminders").start()
    return stop


def _check_secret(authorization: str) -> None:
    """Vercel sends CRON_SECRET with its scheduled calls. Without that setting nobody can use them."""
    secret = os.getenv("CRON_SECRET", "")
    if not secret or not secrets.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Not allowed.")


@router.get("/cron/reminders")
def cron(authorization: Annotated[str, Header()] = ""):
    """The morning run: the daily jobs, and the first spending reminder of the day."""
    _check_secret(authorization)
    with Session(get_engine()) as db:
        out = daily(db, dt.date.today())
        reminded = nudges.send_nudges(db)
        return {**out, "nudges": reminded} if reminded else out


@router.get("/cron/spend-reminder")
def cron_evening(authorization: Annotated[str, Header()] = ""):
    """The evening run, about 12 hours after the morning one."""
    _check_secret(authorization)
    with Session(get_engine()) as db:
        return {"nudges": nudges.send_nudges(db)}
