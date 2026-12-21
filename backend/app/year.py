"""The year plan: a short quiz, a budget for each of the next 12 months, and "can I buy it?".

Vacation months get a bigger budget and the others a smaller one, so that the year still adds
up. The quiz also says how the user handles money (worked out by persona.py), which sets how much
the plan saves and how Buddy talks to them. Personal, like income and goals. The page and Buddy use the same functions.
"""

import datetime as dt
import json
import math
from itertools import accumulate
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import persona
from .auth import CurrentUser, Db
from .db import Bill, Goal, GoalEntry, Income, Receipt, User, YearPlan, shared_ids, today_for
from .goals import goal_out, guess
from .money import Totals, share
from .month import _back, _days
from .receipts import CARRY_MOST, Limit, Month

# How much bigger the budget of a vacation month is than that of other months.
TRIPS = {"simple": 1.25, "comfortable": 1.5, "big": 2.0}
EASY = 0.3  # saving more than this part of a salary is hard to keep up
KINDS = {  # personality: name, part of the income to save, what the page says
    "planner": ("The Planner", 0.3, "You think before you spend and keep money aside. Your plan saves more, because you can keep it up."),
    "balancer": ("The Balancer", 0.2, "You enjoy your money and still keep an eye on it. Your plan leaves room for both."),
    "free": ("The Free Spirit", 0.1, "You like to live in the moment. Your plan starts with small savings, so that it is easy to keep."),
}
TIPS = {
    "planner": "Check the plan once a month. You don’t need to count every day.",
    "balancer": "Pick one category to cut back on before each vacation month, rather than all of them.",
    "free": "Wait a day before buying anything that costs more than a day’s budget.",
    "salaried": "Move your savings to another account on payday, before you spend anything.",
    "self": "Your income can change, so build up three months of bills before a big purchase.",
    "student": "Small amounts count. Saving a little every month matters more than how much.",
    "home": "Agree on the monthly budget together, so that nobody is surprised.",
    "retired": "Keep money for health costs apart from the vacation money.",
}
TALK = {  # for Buddy
    "planner": "a careful planner who likes figures and detail. Give exact numbers and ways to do even better",
    "balancer": "balanced with money. Give practical suggestions that leave room for fun",
    "free": "spontaneous with money and can find budgets hard. Be encouraging, never lecture, and suggest one small step at a time",
}
# What the income is called when the quiz adds it.
INCOMES = {"salaried": "Salary", "self": "Business income", "student": "Pocket money", "home": "Household money", "retired": "Pension"}
WORK = {"salaried": "has a salaried job", "self": "is self-employed", "student": "is a student living on pocket money", "home": "looks after the home", "retired": "is retired and lives on a pension"}

router = APIRouter(prefix="/api/year")


class Purchase(BaseModel):
    price: Limit
    saved: float = Field(0, ge=0, le=9_999_999_999, allow_inf_nan=False, description="Money already put aside for it")
    months: int = Field(12, ge=1, le=120, description="In how many months, this one included")
    upfront: int = Field(100, ge=5, le=100, description="Percentage of the price to save: 100 to pay it all, or such as 20 for the down payment of a loan")

    @property
    def target(self) -> float:
        return round(max(0.01, self.price * self.upfront / 100), 2)


class BigGoal(Purchase):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Afford(Purchase):
    salary: Limit = Field(description="What the user earns each month")


Work = Literal["salaried", "self", "student", "home", "retired"]


class Reply(BaseModel):
    question: Literal[tuple(persona.BANK)] = Field(description="The question's id")
    choice: int = Field(ge=0, le=2, description="The chosen option: 0 for the first, 2 for the last")


def _each_once(v: list[Reply]) -> list[Reply]:
    if len({r.question for r in v}) != len(v):
        raise ValueError("a question was answered twice")
    return v


class Ask(BaseModel):
    """The quiz so far, to find the next question."""

    work: Work
    income: Limit | None = Field(None, description="Monthly salary. Leave out when it is saved already")
    replies: list[Reply] = Field([], max_length=persona.MOST, description="The answers so far. Empty to start")

    _once = field_validator("replies")(_each_once)


class Quiz(BaseModel):
    work: Work
    replies: list[Reply] = Field(min_length=persona.LEAST, max_length=persona.MOST, description="The user's answers to the questions about habits")
    vacations: list[Annotated[int, Field(ge=1, le=12)]] = Field([], max_length=4, description="Vacation months as numbers, 1 for January. These get a bigger budget")
    trip: Literal["simple", "comfortable", "big"] = Field("comfortable", description="How much is spent on vacations")

    _each = field_validator("replies")(_each_once)

    @field_validator("vacations")
    @classmethod
    def once(cls, v: list[int]) -> list[int]:
        return sorted(set(v))


class QuizIn(Quiz):
    income: Limit | None = Field(None, description="Monthly salary. Leave out to keep the income already saved")
    goal: BigGoal | None = Field(None, description="Something new to save for, such as a car. It is added to the savings goals, so leave out goals that exist already")


class MonthBudget(BaseModel):
    month: Month
    budget: Limit


# ---------- working it out ----------
def saving_rate(mix: dict[str, float], work: str) -> float:
    """The part of the income to save, between those of the kinds that the user is a mix of."""
    return round(sum(p * KINDS[k][1] for k, p in mix.items()), 2) * (0.5 if work == "student" else 1)


def _down(v: float) -> float:
    """To three digits, so the year never adds up to more than planned: 36,363 becomes 36,300."""
    if v < 100:
        return math.floor(max(v, 0) * 100) / 100
    step = 10 ** (math.floor(math.log10(v)) - 2)
    return float(math.floor(v / step) * step)


def _living(income: float, bills: float) -> float:
    """The least to keep for living each month: half the income, or the bills and a fifth of it."""
    return min(income, max(income * 0.5, bills + income * 0.2))


def _months_until(due: dt.date, today: dt.date) -> int:
    return max(1, (due.year - today.year) * 12 + due.month - today.month + 1)


def split_year(coming_in: list[float], income: float, bills: float, needs: list[tuple[int, float]], rate: float, trip: str, holidays: list[bool]) -> list[float]:
    """A budget for each month. needs says how much the goals ask to have
    saved after which month (0 for the first), adding up from goal to goal."""
    total, n, v = sum(coming_in), len(holidays), sum(holidays)
    least = _living(income, bills)
    saving = max(0.0, min(total * rate, total - least * n))
    pool = total - saving
    normal = pool / (n - v + v * TRIPS[trip])
    if v and normal < bills:  # the bills have to be paid in the other months too
        normal = min(bills, pool / n)
    normal = _down(normal)
    holiday = _down((pool - normal * (n - v)) / v) if v else 0
    budgets = [max(0.01, holiday if h else normal) for h in holidays]
    for due, amount in needs:  # spend less until a goal is due when it would come too late
        kept = list(accumulate(c - b for c, b in zip(coming_in, budgets)))
        short = amount - min(kept[due:])  # a later vacation must not use up what the goal needs
        room = [max(0.0, b - least) for b in budgets[:due + 1]]
        if short > 0 and sum(room):
            part = min(1.0, short / sum(room))
            budgets[:due + 1] = [max(0.01, _down(b - r * part)) for b, r in zip(budgets, room)]
    return budgets


def _monthly_income(db: Session, user: User) -> list[Income]:
    return list(db.scalars(select(Income).where(Income.user_id == user.id, Income.month.is_(None)).order_by(Income.id)))


def _bills(db: Session, user: User) -> float:
    return sum(float(b.amount or 0) for b in db.scalars(select(Bill).where(Bill.user_id.in_(shared_ids(user)))))


def _goals(db: Session, user: User) -> list[dict]:
    """Goals still to be reached, the most urgent first. left is without what went in this month."""
    found = [goal_out(g) for g in db.scalars(select(Goal).where(Goal.user_id == user.id).order_by(Goal.id))]
    open_ = [{**g, "left": round(g["target"] - g["saved"] + g["this_month"], 2)} for g in found if g["saved"] < g["target"]]
    return sorted(open_, key=lambda g: g["due"] or dt.date.max)


def afford(db: Session, user: User, a: Afford) -> dict:
    """Whether a salary is enough to save for something in time, with the bills and other goals paid."""
    bills, others = _bills(db, user), sum(g["monthly"] or 0 for g in _goals(db, user))
    to_save = round(max(0.0, a.target - a.saved), 2)
    per_month = math.ceil(to_save / a.months * 100) / 100
    spare = max(0.0, a.salary - _living(a.salary, bills) - others)
    return {
        "save_in_total": to_save, "per_month": per_month, "months": a.months, "percent_of_salary": round(per_month / a.salary * 100, 1),
        "can_save_per_month": round(spare, 2), "monthly_bills": round(bills, 2), "other_goals_per_month": round(others, 2),
        "answer": "yes" if per_month <= min(spare, a.salary * EASY) else "tight" if per_month <= spare else "no",
        "possible_in_months": max(1, math.ceil(to_save / spare)) if spare >= 0.01 else None if to_save else 1,
        "highest_price_in_time": round((spare * a.months + a.saved) * 100 / a.upfront),
        "upfront_percent": a.upfront, "rest_to_borrow": round(a.price - a.target, 2) if a.upfront < 100 else 0,
    }


def year_out(db: Session, user: User, today: dt.date | None = None) -> dict:
    """The saved plan with what was really spent. answers is null before the quiz is done."""
    today = today or today_for(user)
    row = db.get(YearPlan, user.id)
    incomes = _monthly_income(db, user)
    regular = round(sum(float(i.amount) for i in incomes), 2)
    out = {"answers": None, "skipped": bool(row), "income": regular, "income_sources": len(incomes), "currency": user.currency}
    if not row or not row.answers:
        return out
    answers, saved, now = json.loads(row.answers), json.loads(row.months), _back(today, 0)
    first, last = saved[0]["month"], saved[-1]["month"]
    extra = {}
    for i in db.scalars(select(Income).where(Income.user_id == user.id, Income.month.between(first, last))):
        extra[i.month] = extra.get(i.month, 0) + float(i.amount)
    spent = {m["month"]: Totals(user) for m in saved if m["month"] <= now}
    for r in db.scalars(select(Receipt).where(
            Receipt.user_id.in_(shared_ids(user)), Receipt.deleted_at.is_(None),
            Receipt.date.between(dt.date.fromisoformat(first + "-01"), dt.date.fromisoformat(f"{last}-{_days(last)}")))):
        if f"{r.date:%Y-%m}" in spent:
            spent[f"{r.date:%Y-%m}"].add(r.currency, share(r))
    # Going over a month's budget takes the difference off the next months, at most CARRY_MOST of each.
    # Months so far count what was really spent when that was more, so savings are never overstated.
    months, kept, lowest, owed = [], 0.0, None, 0.0
    for m in saved:
        comes, taken = regular + extra.get(m["month"], 0), 0.0
        if owed and user.carry_over:
            taken = min(owed, m["budget"] * CARRY_MOST)
            owed -= taken
        to_spend = round(m["budget"] - taken, 2)
        used, over = to_spend, 0.0
        if m["month"] in spent:
            over = max(0.0, spent[m["month"]].total - to_spend)
            used, owed = to_spend + over, owed + over
        kept += comes - used
        if kept < -0.5 and (not lowest or kept < -lowest["amount"]):
            lowest = {"month": m["month"], "amount": round(-kept, 2)}
        months.append({**m, "to_spend": to_spend, "taken_off": round(taken, 2), "over": round(over, 2), "income": round(comes, 2), "saving": round(comes - used, 2),
                       "saved_by_then": round(kept, 2), "spent": round(spent[m["month"]].total, 2) if m["month"] in spent else None})

    # When the goals are reached if the plan is kept from now on. What a later vacation uses up doesn't count.
    ahead, sums, so_far = [m for m in months if m["month"] >= now], [], 0.0
    for m in ahead:
        so_far += m["saving"]
        sums.append(so_far)
    for n in range(len(sums) - 2, -1, -1):
        sums[n] = min(sums[n], sums[n + 1])
    goals, used = [], 0.0
    for g in _goals(db, user):
        used += g["left"]
        ready = next((m["month"] for m, s in zip(ahead, sums) if s >= used - 0.5), None)
        missing = 0 if ready else round(min(g["left"], used - max(0.0, sums[-1] if sums else 0.0)), 2)
        goals.append({"id": g["id"], "name": g["name"], "target": g["target"], "due": g["due"], "ready": ready, "missing_at_the_end": missing,
                      "late": bool(g["due"]) and (ready > f"{g['due']:%Y-%m}" if ready else f"{g['due']:%Y-%m}" <= last)})
    p = persona.describe(db, user, answers, today)
    kind = p["kind"]
    return {
        **out, "skipped": False,
        "answers": {k: answers[k] for k in ("work", "vacations", "trip")} | {"replies": [{"question": k, "choice": v} for k, v in persona.replies_of(answers).items()]},
        "personality": {"kind": kind, "name": KINDS[kind][0], "text": KINDS[kind][2], "answers": p["answers"], "seen": p["seen"],
                        "mix": [{"kind": k, "name": KINDS[k][0], "percent": round(v * 100)} for k, v in p["mix"].items()]},
        "tips": [TIPS[answers["work"]], TIPS[kind]], "this_month": now, "ended": now > last, "months": months,
        "income_in_total": round(sum(m["income"] for m in months), 2), "budget_in_total": round(sum(m["budget"] for m in months), 2),
        "saved_in_total": round(kept, 2), "short": lowest, "goals": goals, "carry_over": user.carry_over, "not_taken_off": round(owed, 2) if user.carry_over else 0,
    }


def save_quiz(db: Session, user: User, body: QuizIn, today: dt.date | None = None) -> dict:
    """Keep the answers and work out the next 12 months, replacing an older plan."""
    today = today or today_for(user)
    incomes = _monthly_income(db, user)
    if body.income is not None and body.income != round(sum(float(i.amount) for i in incomes), 2):
        if len(incomes) > 1:
            raise HTTPException(409, "You have several monthly incomes. Change them under Income on the home page.")
        if incomes:
            incomes[0].amount = body.income
            if incomes[0].name in INCOMES.values():
                incomes[0].name = INCOMES[body.work]
        else:
            db.add(Income(user_id=user.id, name=INCOMES[body.work], amount=body.income))
        db.flush()
        incomes = _monthly_income(db, user)
    if not incomes:
        raise HTTPException(422, "Fill in how much money comes in each month, so the plan can be worked out.")
    if body.goal:
        last = _back(today, 1 - body.goal.months)
        g = Goal(user_id=user.id, name=body.goal.name, kind=guess(body.goal.name), target=body.goal.target, due=dt.date.fromisoformat(f"{last}-{_days(last)}"))
        if body.goal.saved >= 0.01:  # dated before this month, because it doesn't come out of this month's money
            g.entries = [GoalEntry(date=today.replace(day=1) - dt.timedelta(days=1), amount=body.goal.saved)]
        db.add(g)
        db.flush()
    keys = [_back(today, -n) for n in range(12)]
    income = sum(float(i.amount) for i in incomes)
    coming_in = [income] * 12
    for i in db.scalars(select(Income).where(Income.user_id == user.id, Income.month.in_(keys))):
        coming_in[keys.index(i.month)] += float(i.amount)
    needs, asked = [], 0.0
    for g in _goals(db, user):
        if g["due"]:
            months = _months_until(g["due"], today)
            asked += g["left"] * min(1, 12 / months)
            needs.append((min(months, 12) - 1 if g["due"] >= today else 11, asked))
    answers = body.model_dump(include=set(Quiz.model_fields)) | {"seen": persona.observe(db, user, today)}  # seen is kept to learn from
    rate = saving_rate(persona.describe(db, user, answers, today)["mix"], body.work)
    holidays = [int(k[5:]) in body.vacations for k in keys]
    budgets = split_year(coming_in, income, _bills(db, user), needs, rate, body.trip, holidays)
    months = [{"month": k, "vacation": h, "budget": b} for k, h, b in zip(keys, holidays, budgets)]
    db.merge(YearPlan(user_id=user.id, answers=json.dumps(answers), months=json.dumps(months)))
    db.commit()
    persona.learn_if_due(db)
    return year_out(db, user, today)


def set_month(db: Session, user: User, month: str, budget: float) -> dict:
    row = db.scalar(select(YearPlan).where(YearPlan.user_id == user.id).with_for_update())
    months = json.loads(row.months) if row and row.months else []
    found = next((m for m in months if m["month"] == month), None)
    if not found:
        raise HTTPException(404, "That month isn’t in your year plan.")
    found["budget"] = budget
    row.months = json.dumps(months)
    db.commit()
    return year_out(db, user)


def ask(db: Session, user: User, body: Ask) -> dict:
    """The next question about habits. It depends on the answers so far, and can be about the user's own spending."""
    income = body.income or sum(float(i.amount) for i in _monthly_income(db, user)) or None
    return {"question": persona.next_question(db, user, body.work, income, {r.question: r.choice for r in body.replies}), "asked": len(body.replies)}


def about(db: Session, user: User) -> str:
    """What the quiz says about the user, for Buddy's instructions. Holds no text typed by anyone."""
    row = db.get(YearPlan, user.id)
    if not row or not row.answers:
        return ""
    a = json.loads(row.answers)
    return f"\n\nAbout this user, from the quiz they took\n- The user {WORK[a['work']]} and is {TALK[persona.describe(db, user, a)['kind']]}. Let this shape your tone and advice, without labelling the user."


# ---------- routes ----------
@router.get("")
def get_year(user: CurrentUser, db: Db):
    return year_out(db, user)


@router.put("")
def put_year(body: QuizIn, user: CurrentUser, db: Db):
    return save_quiz(db, user, body)


@router.post("/question")
def next_question(body: Ask, user: CurrentUser, db: Db):
    return ask(db, user, body)


@router.post("/skip", status_code=204)
def skip(user: CurrentUser, db: Db):
    """Don't open the quiz at sign-in any more. It stays available on the year page."""
    if not db.get(YearPlan, user.id):
        db.add(YearPlan(user_id=user.id))
        db.commit()


@router.put("/months")
def put_month(body: MonthBudget, user: CurrentUser, db: Db):
    return set_month(db, user, body.month, body.budget)


@router.post("/afford")
def can_afford(body: Afford, user: CurrentUser, db: Db):
    return afford(db, user, body)
