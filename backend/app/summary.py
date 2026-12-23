"""A month in a few lines: what went out and came in, where it went, budgets, goals and bills.

Emailed at the start of each month to those who ask for it (see reminders.py), and shown on the
Account page, where it can also be emailed straight away.
"""

import calendar
import datetime as dt
from collections import defaultdict

from fastapi import APIRouter, HTTPException

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import mail
from .auth import CurrentUser, Db
from .db import Bill, Budget, CategoryBudget, Goal, GoalEntry, Income, Receipt, User, shared_ids, today_for
from .money import Totals, money, share
from .receipts import Month, budget_use, carried

MANUAL_PER_DAY = 3  # emails a user can ask for by hand each day
router = APIRouter(prefix="/api/summary")


def bounds(month: str) -> tuple[dt.date, dt.date]:
    start = dt.date(int(month[:4]), int(month[5:]), 1)
    return start, (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)


def previous(month: str) -> str:
    return f"{bounds(month)[0] - dt.timedelta(days=1):%Y-%m}"


def receipts_in(db: Session, user: User, month: str) -> list[Receipt]:
    return receipts_between(db, user, *bounds(month))


def receipts_between(db: Session, user: User, start: dt.date, end: dt.date) -> list[Receipt]:
    return db.scalars(select(Receipt).where(Receipt.user_id.in_(shared_ids(user)), Receipt.deleted_at.is_(None),
                                            Receipt.date.between(start, end))).all()


def build(db: Session, user: User, month: str, today: dt.date | None = None) -> dict:
    """The month's summary: a subject, sentences for the page, and the email as text and HTML."""
    today = today or today_for(user)
    start, end = bounds(month)
    so_far, cur, name = start <= today <= end, user.currency, f"{start:%B %Y}"
    rows, before = receipts_in(db, user, month), receipts_in(db, user, previous(month))
    total, last, by_cat = Totals(user), Totals(user), defaultdict(lambda: Totals(user))
    for r in rows:
        total.add(r.currency, share(r))
        by_cat[r.category or "Other"].add(r.currency, share(r))
    for r in before:
        last.add(r.currency, share(r))

    lines = [f"You spent {money(cur, total.total)} in {name}{' so far' if so_far else ''}, in {len(rows)} receipt{'' if len(rows) == 1 else 's'}."]
    if last.total and not so_far:
        change = (total.total - last.total) / last.total * 100
        lines.append("About the same as the month before." if abs(change) < 3 else f"That is {abs(change):.0f}% {'more' if change > 0 else 'less'} than {start - dt.timedelta(days=1):%B}.")
    coming = sum(float(i.amount) for i in db.scalars(select(Income).where(Income.user_id == user.id, or_(Income.month.is_(None), Income.month == month))))
    if coming:
        left = coming - total.total
        lines.append(f"Money in: {money(cur, coming)}, so {money(cur, abs(left))} {'was left' if left >= 0 else 'more went out than came in'}{' so far' if so_far and left >= 0 else ''}.")
    top = sorted(((c, t.total) for c, t in by_cat.items() if t.total > 0), key=lambda x: -x[1])[:3]
    if top:
        lines.append("Where it went: " + ", ".join(f"{c} {money(cur, v)}" for c, v in top) + ".")
    rate = lambda r: 1 if r.currency == cur else total.rates.get(r.currency)  # noqa: E731
    priced = [(r, (share(r) or 0) * rate(r)) for r in rows if rate(r)]
    if priced:
        big, v = max(priced, key=lambda x: x[1])
        vendor = " ".join((big.vendor or "A receipt").split())[:60]  # receipt text is untrusted: one short line only
        lines.append(f"Biggest: {vendor}, {money(cur, v)} on {big.date:%d %B}.")
    if total.other:
        lines.append("Not counted, as there is no exchange rate: " + ", ".join(money(c, v) for c, v in total.left_out().items()) + ".")

    over = []
    for table, key in ((Budget, "payment"), (CategoryBudget, "category")):
        for b in db.scalars(select(table).where(table.user_id == user.id)):
            spent = Totals(user)
            for r in rows:
                if getattr(r, key) == getattr(b, key):
                    spent.add(r.currency, share(r))
            if spent.total > float(b.monthly_limit):
                over.append(f"{getattr(b, key)} by {money(cur, spent.total - float(b.monthly_limit))}")
    if over:
        lines.append(("Over budget so far: " if so_far else "Went over budget: ") + ", ".join(over) + ".")
    elif db.scalar(select(Budget.user_id).where(Budget.user_id == user.id).limit(1)) or db.scalar(select(CategoryBudget.user_id).where(CategoryBudget.user_id == user.id).limit(1)):
        lines.append("Every budget held" + (" so far." if so_far else ". Well done!"))
    if not so_far and over and user.carry_over and f"{today:%Y-%m}" == f"{end + dt.timedelta(days=1):%Y-%m}":
        taken = sum(v for part in carried(db, user, today).values() for v in part.values())
        if taken:
            lines.append(f"So {money(cur, taken)} comes off this month's budgets.")

    goals = db.scalars(select(Goal).where(Goal.user_id == user.id)).all()
    put = sum(float(e.amount) for e in db.scalars(select(GoalEntry).join(Goal).where(Goal.user_id == user.id, GoalEntry.date.between(start, end))))
    if put:
        lines.append(f"Put towards your goals: {money(cur, put)}.")
    reached = [g.name for g in goals if sum(float(e.amount) for e in g.entries) >= float(g.target)]
    if reached:
        lines.append("Reached: " + ", ".join(reached) + "!")
    if so_far:
        unpaid = [b for b in db.scalars(select(Bill).where(Bill.user_id.in_(shared_ids(user))).order_by(Bill.due_day)) if b.paid_for != month]
        if unpaid:
            lines.append("Still to pay this month: " + ", ".join(f"{b.name} (day {b.due_day})" for b in unpaid[:5]) + ".")
    else:
        lines.append("The detailed PDF report is on the Summary page.")
    subject = f"Your {name} in Budget Buddy: {money(cur, total.total)} spent"
    return {"month": month, "subject": subject, "lines": lines, "so_far": so_far}


def week(db: Session, user: User, monday: dt.date) -> dict | None:
    """The seven days before this Monday, and the bills of the seven after. None when there is nothing to say."""
    start, end, cur = monday - dt.timedelta(days=7), monday - dt.timedelta(days=1), user.currency
    rows = receipts_between(db, user, start, end)
    total, last, by_cat = Totals(user), Totals(user), defaultdict(lambda: Totals(user))
    for r in rows:
        total.add(r.currency, share(r))
        by_cat[r.category or "Other"].add(r.currency, share(r))
    for r in receipts_between(db, user, start - dt.timedelta(days=7), end - dt.timedelta(days=7)):
        last.add(r.currency, share(r))
    due = []
    for b in db.scalars(select(Bill).where(Bill.user_id.in_(shared_ids(user)))):
        for day in (monday + dt.timedelta(days=n) for n in range(7)):  # may run into the next month
            if day.day == min(b.due_day, calendar.monthrange(day.year, day.month)[1]) and b.paid_for != f"{day:%Y-%m}":
                due.append((day, b))
    if not rows and not due:
        return None
    lines = [f"You spent {money(cur, total.total)} from {start:%d %B} to {end:%d %B}, in {len(rows)} receipt{'' if len(rows) == 1 else 's'}."]
    if last.total > 0:
        diff = total.total - last.total
        lines.append("The same as the week before." if abs(diff) < 0.01 else f"That is {money(cur, abs(diff))} {'more' if diff > 0 else 'less'} than the week before.")
    top = sorted(((c, t.total) for c, t in by_cat.items() if t.total > 0), key=lambda x: -x[1])[:3]
    if top:
        lines.append("Where it went: " + ", ".join(f"{c} {money(cur, v)}" for c, v in top) + ".")
    if total.other:
        lines.append("Not counted, as there is no exchange rate: " + ", ".join(money(c, v) for c, v in total.left_out().items()) + ".")
    tight = [f"{b['name']} {b['spent'].total / b['limit'] * 100:.0f}% used" for b in budget_use(db, user, monday) if b["limit"] > 0 and b["spent"].total >= b["limit"] * 0.8]
    if tight:
        lines.append("Budgets to watch this month: " + ", ".join(tight) + ".")
    if due:
        due.sort(key=lambda x: x[0])
        lines.append("Bills this week: " + ", ".join(f"{b.name} on {day:%A}" + ("" if b.amount is None else f" ({money(cur, float(b.amount))})") for day, b in due) + ".")
    return {"subject": f"Your week: {money(cur, total.total)} spent", "lines": lines}


def as_email(s: dict) -> tuple[str, str]:
    """Text and HTML versions."""
    link, off = mail.public_url(), "You can turn these emails off on the Account page."
    text = "\n".join([*s["lines"], "", f"Open Budget Buddy: {link}", off])
    return text, mail.page(s["subject"], s["lines"], ("Open Budget Buddy", link), off)


def send(user: User, s: dict) -> bool:
    text, page = as_email(s)
    return mail.try_send(user.email, s["subject"], text, page)


@router.get("")
def get_summary(user: CurrentUser, db: Db, month: Month | None = None):
    month = month or f"{today_for(user):%Y-%m}"
    if not 1 <= int(month[5:]) <= 12:
        raise HTTPException(422, "No such month.")
    return build(db, user, month)


@router.post("/email")
def email_summary(user: CurrentUser, db: Db):
    """This month so far, to the user's own address. A few a day, so it can't be used to flood an inbox."""
    if not mail.configured():
        raise HTTPException(503, "Email isn't set up on this server yet, so nothing can be sent.")
    if not user.email_verified:
        raise HTTPException(403, "Confirm your email address first. The account page can send you the link.")
    today = today_for(user)
    day, _, n = (user.manual_mail or "").partition(":")
    n = int(n) if day == f"{today}" and n.isdigit() else 0  # anything else in the column counts as none
    if n >= MANUAL_PER_DAY:
        raise HTTPException(429, f"You can send yourself {MANUAL_PER_DAY} summaries a day. Try again tomorrow.")
    user.manual_mail = f"{today}:{n + 1}"
    db.commit()
    if not send(user, build(db, user, f"{today:%Y-%m}", today)):
        raise HTTPException(502, "The email could not be sent. Check the email settings on the server.")
    return {"sent_to": user.email}
