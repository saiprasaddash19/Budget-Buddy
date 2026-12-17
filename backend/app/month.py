"""This month at a glance: income, money left, a forecast, likely monthly bills and suggested budgets.

Income is personal, like budgets and goals. Spending and bills are the household's. The page
and Buddy both use plan(), so they always give the same answer.
"""

import calendar
import datetime as dt
import math
from collections import defaultdict
from statistics import mean, median
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .auth import CurrentUser, Db
from .db import Bill, CategoryBudget, Goal, GoalEntry, Income, Receipt, User, shared_ids
from .extract import CATEGORIES
from .money import Totals
from .receipts import Limit, Month

HISTORY = 3  # complete months that averages and suggestions are based on
PRIOR_DAYS = 10  # how much past months count in the forecast, so one big day early on doesn't run away with it
BILL_LIKE = {"Electricity", "Internet & phone", "Rent"}  # two months in a row are enough to suggest a bill

router = APIRouter(prefix="/api/month")


class IncomeIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    amount: Limit
    month: Month | None = None


def _income_out(i: Income) -> dict:
    return {"id": i.id, "name": i.name, "amount": float(i.amount), "month": i.month}


def own_income(db: Session, user: User, income_id: int) -> Income:
    i = db.scalar(select(Income).where(Income.id == income_id, Income.user_id == user.id))
    if not i:
        raise HTTPException(404, "Income not found.")
    return i


# ---------- working it out ----------
def _back(d: dt.date, months: int) -> str:
    """The month so many months before this date, as YYYY-MM."""
    n = d.year * 12 + d.month - 1 - months
    return f"{n // 12}-{n % 12 + 1:02d}"


def _days(month: str) -> int:
    return calendar.monthrange(int(month[:4]), int(month[5:]))[1]


def _round_up(v: float) -> float:
    """To two digits: 3,420 becomes 3,500."""
    step = 10 ** max(0, math.floor(math.log10(v)) - 1)
    return float(math.ceil(v / step) * step)


def _same(a: str, b: str) -> bool:
    """Whether a shop and a bill are the same: "City Gym" and "City Gym Ltd"."""
    a, b = a.strip().lower(), b.strip().lower()
    return a == b != "" or (min(len(a), len(b)) > 3 and (a in b or b in a))


def _repeating(rows: list[tuple[Receipt, float | None]], bills: list[Bill], today: dt.date) -> list[dict]:
    """Payments to the same place, once a month for about the same amount, that aren't a bill yet."""
    by_vendor = defaultdict(list)
    for r, worth in rows:
        if r.vendor.strip() and worth and worth > 0:
            by_vendor[r.vendor.strip().lower()].append((r, worth))
    found = []
    for paid in by_vendor.values():
        paid.sort(key=lambda x: x[0].date)
        last = paid[-1][0]
        months = {f"{r.date:%Y-%m}" for r, _ in paid}
        amounts, days = [w for _, w in paid], [r.date.day for r, _ in paid]
        usual = median(amounts)
        if (
            len(months) != len(paid)  # more than once in a month
            or len(months) < (2 if last.category in BILL_LIKE else 3)
            or f"{last.date:%Y-%m}" not in (_back(today, 0), _back(today, 1))  # stopped
            or any(_back(last.date, n) not in months for n in range(len(months)))  # skipped a month
            or max(abs(a - usual) for a in amounts) > usual * 0.3
            or max(days) - min(days) > 8
            or any(_same(last.vendor, b.name) for b in bills)
        ):
            continue
        steady = max(abs(a - usual) for a in amounts) <= usual * 0.02
        found.append({"name": last.vendor, "amount": round(amounts[-1], 2) if steady else None, "about": round(usual, 2), "category": last.category,
                      "payment": last.payment, "due_day": round(median(days)), "months": len(months),
                      "receipt_id": last.id if f"{last.date:%Y-%m}" == _back(today, 0) else None})
    return sorted(found, key=lambda x: -x["about"])


def plan(db: Session, user: User, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    month, days = _back(today, 0), _days(_back(today, 0))
    totals = Totals(user)

    def worth(r: Receipt) -> float | None:  # None when there is no exchange rate
        rate = 1 if r.currency == totals.home else totals.rates.get(r.currency)
        return None if r.total is None or not rate else float(r.total) * rate

    since = dt.date.fromisoformat(_back(today, 6) + "-01")
    until = today.replace(day=days)
    shared = shared_ids(user)
    rows = [(r, worth(r)) for r in db.scalars(select(Receipt).where(
        Receipt.user_id.in_(shared), Receipt.deleted_at.is_(None), Receipt.date.between(since, until)))]
    bills = db.scalars(select(Bill).where(Bill.user_id.in_(shared))).all()

    per_month = defaultdict(lambda: defaultdict(float))  # month: category: spent
    loose = defaultdict(lambda: defaultdict(float))  # the same, without bills
    for r, w in rows:
        if w is not None:
            key = f"{r.date:%Y-%m}"
            per_month[key][r.category] += w
            if not any(b.receipt_id == r.id or _same(r.vendor, b.name) for b in bills):
                loose[key][r.category] += w
        if f"{r.date:%Y-%m}" == month:
            totals.add(r.currency, r.total)

    # What is still to pay this month. A bill that varies counts as much as it usually was.
    due, unknown = defaultdict(float), 0
    for b in bills:
        if b.paid_for == month:
            continue
        usual = [w for r, w in rows if w is not None and _same(r.vendor, b.name)]
        if b.amount is None and not usual:
            unknown += 1
        due[b.category] += float(b.amount) if b.amount is not None else mean(usual) if usual else 0

    # Complete months since the first receipt. An empty month in between counts as nothing spent.
    past = [m for m in (_back(today, n) for n in range(1, HISTORY + 1)) if any(x <= m for x in per_month)]
    past_days, after = sum(map(_days, past)), days - today.day

    def forecast(category: str | None = None) -> float:
        def pick(of) -> float:
            return of[category] if category else sum(of.values())

        prior = sum(pick(loose[m]) for m in past) / past_days if past else None
        now = pick(loose[month])
        daily = now / max(today.day, 7) if prior is None else (now + prior * PRIOR_DAYS) / (today.day + PRIOR_DAYS)
        return pick(per_month[month]) + pick(due) + max(0.0, daily) * after

    limits = {b.category: float(b.monthly_limit) for b in db.scalars(select(CategoryBudget).where(CategoryBudget.user_id == user.id))}
    incomes = db.scalars(select(Income).where(Income.user_id == user.id, or_(Income.month.is_(None), Income.month >= month)).order_by(Income.id)).all()
    income = sum(float(i.amount) for i in incomes if i.month in (None, month))
    saved = max(0.0, sum(float(a) for a in db.scalars(
        select(GoalEntry.amount).join(Goal).where(Goal.user_id == user.id, GoalEntry.date.between(today.replace(day=1), until)))))
    spent, to_pay = totals.total, sum(due.values())
    left = income - spent - to_pay - saved if income else None
    averages = {c: sum(per_month[m][c] for m in past) / len(past) for c in CATEGORIES} if past else {}
    return {
        "month": month, "today": today, "currency": user.currency, "days_left": after + 1,
        "incomes": [_income_out(i) for i in incomes], "income": round(income, 2),
        "spent": round(spent, 2), "not_included_no_exchange_rate": totals.left_out(),
        "bills_to_pay": round(to_pay, 2), "bills_without_amount": unknown, "put_into_goals": round(saved, 2),
        "left": None if left is None else round(left, 2), "left_per_day": None if left is None else round(max(0.0, left) / (after + 1), 2),
        "forecast": round(forecast(), 2),
        "budgets_at_risk": [{"category": c, "limit": v, "spent": round(per_month[month][c], 2), "forecast": round(f, 2)}
                            for c, v in limits.items() if (f := forecast(c)) > v],
        "looks_like_bills": _repeating(rows, bills, today),
        "suggested_budgets": [{"category": c, "monthly_average": round(v, 2), "suggested": _round_up(v), "current": limits.get(c)}
                              for c, v in averages.items() if v >= 1],
        "based_on_months": past[::-1],
    }


# ---------- routes ----------
@router.get("")
def get_month(user: CurrentUser, db: Db):
    return plan(db, user)


@router.post("/income", status_code=201)
def add_income(body: IncomeIn, user: CurrentUser, db: Db):
    i = Income(user_id=user.id, **body.model_dump())
    db.add(i)
    db.commit()
    return _income_out(i)


@router.put("/income/{income_id}")
def update_income(income_id: int, body: IncomeIn, user: CurrentUser, db: Db):
    i = own_income(db, user, income_id)
    for k, v in body.model_dump().items():
        setattr(i, k, v)
    db.commit()
    return _income_out(i)


@router.delete("/income/{income_id}", status_code=204)
def delete_income(income_id: int, user: CurrentUser, db: Db):
    db.delete(own_income(db, user, income_id))
    db.commit()
