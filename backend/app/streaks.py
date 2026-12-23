"""Days without spending: the streak now, the best one, a target for the month, and badges.

Only the user's own receipts count, not the household's. Monthly bills don't end a streak, because
nobody can choose not to pay rent today. A day without a receipt counts as a day without spending,
so it all rests on adding what is spent, and the page says so."""

import datetime as dt
import json

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import CurrentUser, Db
from .db import Goal, GoalEntry, Receipt, User

GRID = 28  # days shown on the home page
LOOK_BACK = 365

router = APIRouter(prefix="/api/streaks")


class Target(BaseModel):
    days: int | None = Field(None, ge=1, le=31)  # empty turns it off


def overview(db: Session, user: User, today: dt.date, is_bill) -> dict:
    """is_bill tells whether a receipt, given as (id, vendor), pays a monthly bill."""
    rows = db.execute(select(Receipt.id, Receipt.vendor, Receipt.date, Receipt.total, Receipt.splits).where(
        Receipt.user_id == user.id, Receipt.deleted_at.is_(None), Receipt.date.between(today - dt.timedelta(days=LOOK_BACK), today))).all()
    # What others owe is not the user's spending, so a bill paid entirely for others doesn't count either.
    own = lambda r: float(r.total or 0) - sum(s["amount"] for s in json.loads(r.splits or "[]"))  # noqa: E731
    spent = {r.date for r in rows if own(r) > 0.005 and not is_bill(r.id, r.vendor)}
    first = min((r.date for r in rows), default=None)  # nothing is known about the days before it
    yesterday = today - dt.timedelta(days=1)

    best = run = 0
    if first:
        for n in range((yesterday - first).days + 1):  # today isn't over yet
            run = 0 if first + dt.timedelta(days=n) in spent else run + 1
            best = max(best, run)
    now = 0 if today in spent else run
    month = sum(1 for n in range(1, today.day) if first and (d := today.replace(day=n)) >= first and d not in spent)
    count = db.scalar(select(func.count()).select_from(Receipt).where(Receipt.user_id == user.id, Receipt.deleted_at.is_(None)))
    reached = any(sum(float(a) for a in db.scalars(select(GoalEntry.amount).where(GoalEntry.goal_id == g.id))) >= float(g.target)
                  for g in db.scalars(select(Goal).where(Goal.user_id == user.id)))
    badges = [("First receipt", "Add a receipt", count >= 1), ("Record keeper", "Add 50 receipts", count >= 50), ("Archivist", "Add 250 receipts", count >= 250),
              ("Three quiet days", "3 days in a row without spending", best >= 3), ("Quiet week", "7 days in a row without spending", best >= 7),
              ("Dream come true", "Reach a goal", reached)]
    start = today - dt.timedelta(days=GRID - 1)
    return {
        "streak": now, "best": best, "this_month": month, "target": user.no_spend_target, "spent_today": today in spent,
        "days": [{"date": d, "kind": "unknown" if not first or d < first else "spent" if d in spent else "today" if d == today else "free"}
                 for d in (start + dt.timedelta(days=n) for n in range(GRID))],
        "badges": [{"name": n, "how": h, "earned": bool(e)} for n, h, e in badges],
    }


@router.put("/target")
def set_target(body: Target, user: CurrentUser, db: Db):
    user.no_spend_target = body.days
    db.commit()
    return {"target": user.no_spend_target}
