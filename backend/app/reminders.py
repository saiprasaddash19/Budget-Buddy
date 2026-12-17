"""Emails about monthly bills: one when a bill is nearly due and one if it becomes overdue.

A background thread checks for them. On Vercel, where threads don't go on between requests, the
daily job in vercel.json calls /api/cron/reminders instead."""

import calendar
import datetime as dt
import logging
import os
import secrets
import threading
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import mail
from .db import Bill, User, get_engine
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
        readers = [u for u in people if u.email_reminders]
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
            delivered = sum(mail.try_send(u.email, subject, body) for u in readers)
            sent += delivered
            if delivered:
                for b, mark, _ in due:
                    b.reminded = mark
        db.commit()
    return sent


def _loop(stop: threading.Event) -> None:
    while not stop.wait(CHECK_SECONDS if _loop.started else 20):
        _loop.started = True
        now = dt.datetime.now()
        if now.hour < FIRST_HOUR or not mail.configured():
            continue
        try:
            with Session(get_engine()) as db:
                send_due(db, now.date())
        except Exception:  # keep the loop alive; the next round tries again
            log.exception("Bill reminders failed")


_loop.started = False


def start() -> threading.Event:
    """Run in the background until the returned event is set."""
    stop = threading.Event()
    if ON_VERCEL:
        return stop
    threading.Thread(target=_loop, args=(stop,), daemon=True, name="bill-reminders").start()
    return stop


@router.get("/cron/reminders")
def cron(authorization: Annotated[str, Header()] = ""):
    """Vercel sends CRON_SECRET with its daily call. Without that setting nobody can use this."""
    secret = os.getenv("CRON_SECRET", "")
    if not secret or not secrets.compare_digest(authorization.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Not allowed.")
    if not mail.configured():
        return {"sent": 0}
    with Session(get_engine()) as db:
        return {"sent": send_due(db, dt.date.today())}
