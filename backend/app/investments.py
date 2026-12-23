"""Money set aside to invest: a share of each month's income, and what was actually invested.

Both are personal, like income and goals. Investing is not spending, so it never counts against
budgets; month.plan() takes it off the money left. This only keeps track: it moves no money."""

import datetime as dt
from collections import defaultdict
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from .auth import CurrentUser, Db
from .db import Investment, today_for
from .receipts import Limit

Kind = Literal["SIP / Mutual fund", "Stocks", "Fixed deposit", "PPF / Pension", "Gold", "Other"]

router = APIRouter(prefix="/api/investments")


class Share(BaseModel):
    percent: float = Field(ge=0, le=100, allow_inf_nan=False)


class InvestmentIn(BaseModel):
    amount: Limit
    kind: Kind = "Other"
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    date: dt.date | None = None


def entry_out(i: Investment) -> dict:
    return {"id": i.id, "date": i.date, "amount": float(i.amount), "kind": i.kind, "note": i.note}


def overview(db, user) -> dict:
    rows = db.scalars(select(Investment).where(Investment.user_id == user.id).order_by(Investment.date.desc(), Investment.id.desc())).all()
    by_kind = defaultdict(float)
    for i in rows:
        by_kind[i.kind] += float(i.amount)
    return {"percent": user.invest_percent, "kinds": list(get_args(Kind)), "total": round(sum(by_kind.values()), 2),
            "by_kind": {k: round(v, 2) for k, v in by_kind.items()}, "entries": [entry_out(i) for i in rows]}


@router.get("")
def get_investments(user: CurrentUser, db: Db):
    return overview(db, user)


@router.put("/share")
def set_share(body: Share, user: CurrentUser, db: Db):
    user.invest_percent = body.percent
    db.commit()
    return overview(db, user)


@router.post("", status_code=201)
def add(body: InvestmentIn, user: CurrentUser, db: Db):
    db.add(Investment(user_id=user.id, **{**body.model_dump(), "date": body.date or today_for(user)}))
    db.commit()
    return overview(db, user)


@router.delete("/{investment_id}")
def remove(investment_id: int, user: CurrentUser, db: Db):
    i = db.scalar(select(Investment).where(Investment.id == investment_id, Investment.user_id == user.id))
    if not i:
        raise HTTPException(404, "Investment not found.")
    db.delete(i)
    db.commit()
    return overview(db, user)
