"""This month at a glance: income, money left, a forecast, likely monthly bills and suggested budgets.

Income is personal, like budgets and goals. Spending and bills are the household's. The page
and Buddy both use plan(), so they always give the same answer.
"""

import calendar
import datetime as dt
import json
import math
from collections import defaultdict
from statistics import mean, median
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .auth import CurrentUser, Db
from .db import Bill, CategoryBudget, Goal, GoalEntry, Income, Investment, Receipt, User, shared_ids, today_for
from .extract import CATEGORIES
from .money import Totals, money, share
from .receipts import Limit, Month, carried
from . import streaks

HISTORY = 3  # complete months that averages and suggestions are based on
PRIOR_DAYS = 10  # how much past months count in the forecast, so one big day early on doesn't run away with it
ENDING_DAYS = 30  # how long before its end a warranty is mentioned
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


def _stands_out(rows: list[tuple[Receipt, float | None]], bills: list[Bill], past: list[str], today: dt.date, home: str) -> list[dict]:
    """Price rises, unusually large purchases and categories that differ from earlier months."""
    rows = sorted(((r, w) for r, w in rows if w is not None and r.date <= today), key=lambda x: (x[0].date, x[0].id))
    month, found = f"{today:%Y-%m}", []

    # The same payment that went up, after being steady at least twice.
    paid, prices = defaultdict(list), defaultdict(list)
    for r, _ in rows:
        if r.vendor.strip() and r.total and r.total > 0:
            paid[r.vendor.strip().lower(), r.currency].append(r)
            for i in json.loads(r.items) if r.items else []:
                if (i["amount"] or 0) > 0:
                    prices[r.vendor.strip().lower(), r.currency, i["name"].strip().lower()].append((r, i["name"].strip(), i["amount"] / i["qty"]))
    for (_, cur), l in paid.items():
        if len(l) < 3 or f"{l[-1].date:%Y-%m}" != month or len({f"{r.date:%Y-%m}" for r in l}) != len(l):
            continue
        older, before, now = (float(r.total) for r in l[-3:])
        if abs(older - before) <= before * 0.01 and now > before * 1.03:
            found.append({"kind": "price", "text": f"{l[-1].vendor} went up from {money(cur, before)} to {money(cur, now)}."})
    for (_, cur, _), l in prices.items():
        (a, _, before), (b, name, now) = l[-2] if len(l) > 1 else l[-1], l[-1]
        if a.date < b.date and f"{b.date:%Y-%m}" == month and now > before * 1.1:
            found.append({"kind": "price", "text": f"{name} at {b.vendor} now costs {money(cur, now)}, up from {money(cur, before)}."})
    found = found[:3]

    bill_names = [b.name for b in bills]
    loose = [(r, w) for r, w in rows if not any(_same(r.vendor, n) for n in bill_names)]
    for r, w in loose:
        usual = [x for o, x in loose if o.category == r.category and o.date < r.date]
        if f"{r.date:%Y-%m}" == month and len(usual) >= 4 and w > 3 * median(usual) > 0:
            found.append({"kind": "large", "text": f"{r.vendor or 'A receipt'} on {r.date.day} {r.date:%B} was {money(home, w)}, much more than you usually spend at once on {r.category.lower()}."})

    # Compared with the same days of earlier months. One month alone says too little.
    if len(past) >= 2:
        def by_now(m: str, category: str | None = None) -> float:
            return sum(w for r, w in loose if f"{r.date:%Y-%m}" == m and r.date.day <= today.day and category in (None, r.category))

        usual_all = mean(by_now(m) for m in past)
        for c in CATEGORIES:
            now, usual = by_now(month, c), mean(by_now(m, c) for m in past)
            if usual > 0 and now > usual * 1.5 and now - usual > usual_all * 0.1:
                found.append({"kind": "more", "text": f"You have spent {money(home, now)} on {c.lower()} so far, against about {money(home, usual)} by this day in earlier months."})
        now = by_now(month)
        if today.day >= 7 and 0 < now < usual_all * 0.8:
            found.append({"kind": "less", "text": f"Well done: apart from bills you have spent {money(home, now)} so far, {money(home, usual_all - now)} less than usual by this day."})
    return found[:6]


def _owed(db: Session, user: User) -> list[dict]:
    """What others still have to pay back for bills that the user paid."""
    people = {}
    for r in db.scalars(select(Receipt).where(Receipt.user_id == user.id, Receipt.deleted_at.is_(None), Receipt.splits.is_not(None)).order_by(Receipt.date, Receipt.id)):
        for s in json.loads(r.splits):
            if not s["paid"]:
                p = people.setdefault((s["name"].lower(), r.currency), {"name": s["name"], "currency": r.currency, "amount": 0, "for": []})
                p["amount"] = round(p["amount"] + s["amount"], 2)
                p["for"].append({"receipt_id": r.id, "vendor": r.vendor, "date": r.date, "amount": s["amount"]})
    return sorted(people.values(), key=lambda p: -p["amount"])


def plan(db: Session, user: User, today: dt.date | None = None) -> dict:
    today = today or today_for(user)
    month, days = _back(today, 0), _days(_back(today, 0))
    totals = Totals(user)

    def worth(r: Receipt, v) -> float | None:  # None when there is no exchange rate
        rate = 1 if r.currency == totals.home else totals.rates.get(r.currency)
        return None if v is None or not rate else float(v) * rate

    since = dt.date.fromisoformat(_back(today, 6) + "-01")
    until = today.replace(day=days)
    shared = shared_ids(user)
    found = list(db.scalars(select(Receipt).where(
        Receipt.user_id.in_(shared), Receipt.deleted_at.is_(None), Receipt.date.between(since, until))))
    rows = [(r, worth(r, share(r))) for r in found]
    full = [(r, worth(r, r.total)) for r in found]  # with the parts that others owe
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
            totals.add(r.currency, share(r))

    # What is still to pay this month. A bill that varies counts as much as it usually was.
    due, unknown = defaultdict(float), 0
    for b in bills:
        if b.paid_for == month:
            continue
        usual = [w for r, w in full if w is not None and _same(r.vendor, b.name)]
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
    taken = carried(db, user, today)["category"]
    incomes = db.scalars(select(Income).where(Income.user_id == user.id, or_(Income.month.is_(None), Income.month >= month)).order_by(Income.id)).all()
    income = sum(float(i.amount) for i in incomes if i.month in (None, month))
    saved = max(0.0, sum(float(a) for a in db.scalars(
        select(GoalEntry.amount).join(Goal).where(Goal.user_id == user.id, GoalEntry.date.between(today.replace(day=1), until)))))
    spent, to_pay = totals.total, sum(due.values())
    invested = float(sum(db.scalars(select(Investment.amount).where(Investment.user_id == user.id, Investment.date.between(today.replace(day=1), until)))))
    target = round(income * user.invest_percent / 100, 2)
    set_aside = max(target, invested)  # the planned share is kept back before it is invested
    left = income - spent - to_pay - saved - set_aside if income else None
    averages = {c: sum(per_month[m][c] for m in past) / len(past) for c in CATEGORIES} if past else {}
    return {
        "month": month, "today": today, "currency": user.currency, "days_left": after + 1,
        "incomes": [_income_out(i) for i in incomes], "income": round(income, 2),
        "spent": round(spent, 2), "not_included_no_exchange_rate": totals.left_out(),
        "bills_to_pay": round(to_pay, 2), "bills_without_amount": unknown, "put_into_goals": round(saved, 2),
        "investing": {"percent": user.invest_percent, "target": target, "done": round(invested, 2),
                      "to_go": round(max(0.0, target - invested), 2), "set_aside": round(set_aside, 2)},
        "left": None if left is None else round(left, 2), "left_per_day": None if left is None else round(max(0.0, left) / (after + 1), 2),
        "forecast": round(forecast(), 2),
        "budgets_at_risk": [{"category": c, "limit": round(v - taken.get(c, 0), 2), "taken_off": taken.get(c, 0), "spent": round(per_month[month][c], 2), "forecast": round(f, 2)}
                            for c, v in limits.items() if (f := forecast(c)) > v - taken.get(c, 0)],
        "no_spend_days": streaks.overview(db, user, today, lambda rid, vendor: any(b.receipt_id == rid or _same(vendor, b.name) for b in bills)),
        "looks_like_bills": _repeating(full, bills, today),
        "stands_out": _stands_out(rows, bills, past, today, totals.home),
        "owed_to_you": _owed(db, user),
        "warranties_ending": [{"receipt_id": r.id, "vendor": r.vendor, "until": r.keep_until, "days_left": (r.keep_until - today).days} for r in db.scalars(
            select(Receipt).where(Receipt.user_id.in_(shared), Receipt.deleted_at.is_(None), Receipt.keep_until.between(today, today + dt.timedelta(days=ENDING_DAYS)))
            .order_by(Receipt.keep_until))],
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
