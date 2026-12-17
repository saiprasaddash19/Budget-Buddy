"""Savings goals. They are personal, like budgets, and in the user's own currency."""

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import AfterValidator, BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import CurrentUser, Db
from .db import Goal, GoalEntry, User
from .receipts import Amount, Limit

router = APIRouter(prefix="/api/goals")


def _not_zero(v: float) -> float:
    if not round(v, 2):
        raise ValueError("the amount cannot be zero")
    return v


class GoalIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    target: Limit
    due: dt.date | None = None


class EntryIn(BaseModel):
    amount: Annotated[Amount, AfterValidator(_not_zero)]  # negative takes money out
    date: dt.date = Field(default_factory=dt.date.today)


def goal_out(g: Goal) -> dict:
    """monthly is what to save each month, this one included, to be done by the due date."""
    today, saved = dt.date.today(), float(sum(e.amount for e in g.entries))
    month = float(sum(e.amount for e in g.entries if (e.date.year, e.date.month) == (today.year, today.month)))
    target, monthly = float(g.target), None
    if g.due and saved < target:
        months = max(1, (g.due.year - today.year) * 12 + g.due.month - today.month + 1)
        monthly = round(max(0.0, target - (saved - month)) / months, 2)
    return {
        "id": g.id, "name": g.name, "target": target, "due": g.due,
        "saved": round(saved, 2), "this_month": round(month, 2), "monthly": monthly,
        "entries": [{"id": e.id, "date": e.date, "amount": float(e.amount)} for e in g.entries],
    }


def own_goal(db: Session, user: User, goal_id: int) -> Goal:
    g = db.scalar(select(Goal).where(Goal.id == goal_id, Goal.user_id == user.id))
    if not g:
        raise HTTPException(404, "Goal not found.")
    return g


@router.get("")
def list_goals(user: CurrentUser, db: Db):
    return [goal_out(g) for g in db.scalars(select(Goal).where(Goal.user_id == user.id).order_by(Goal.id))]


@router.post("", status_code=201)
def add_goal(body: GoalIn, user: CurrentUser, db: Db):
    g = Goal(user_id=user.id, **body.model_dump())
    db.add(g)
    db.commit()
    return goal_out(g)


@router.put("/{goal_id}")
def update_goal(goal_id: int, body: GoalIn, user: CurrentUser, db: Db):
    g = own_goal(db, user, goal_id)
    for k, v in body.model_dump().items():
        setattr(g, k, v)
    db.commit()
    return goal_out(g)


@router.delete("/{goal_id}", status_code=204)
def delete_goal(goal_id: int, user: CurrentUser, db: Db):
    db.delete(own_goal(db, user, goal_id))
    db.commit()


@router.post("/{goal_id}/entries", status_code=201)
def add_entry(goal_id: int, body: EntryIn, user: CurrentUser, db: Db):
    g = own_goal(db, user, goal_id)
    db.add(GoalEntry(goal_id=g.id, **body.model_dump()))
    db.commit()
    db.refresh(g)
    return goal_out(g)


@router.delete("/{goal_id}/entries/{entry_id}")
def delete_entry(goal_id: int, entry_id: int, user: CurrentUser, db: Db):
    g = own_goal(db, user, goal_id)
    g.entries = [e for e in g.entries if e.id != entry_id]
    db.commit()
    db.refresh(g)
    return goal_out(g)
