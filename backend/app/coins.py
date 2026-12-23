"""A coin for opening the site each day: more for every day in a row, up to a week, then it starts over.

Coins buy colours for the site and nothing else. They are worth no money and can't be passed on."""

import datetime as dt
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import CurrentUser, Db
from .db import User, today_for

WEEK = (5, 5, 10, 10, 15, 15, 40)  # for the first to the seventh day in a row
LOOKS = {"forest": 50, "ocean": 50, "berry": 100, "sunset": 100}  # styles.css has the colours

router = APIRouter(prefix="/api/coins")


class Look(BaseModel):
    look: Literal[("", *LOOKS)]  # empty is the usual one


def _out(user: User, today: dt.date) -> dict:
    # A day ahead of the user's is possible after flying west: it counts as collected today.
    collected = bool(user.coin_day) and user.coin_day >= f"{today}"
    run = user.coin_run if collected or user.coin_day == f"{today - dt.timedelta(days=1)}" else 0
    step = (run - 1) % 7 if collected else run % 7
    return {"coins": user.coins, "collected": collected, "run": run, "step": step, "week": WEEK, "today": WEEK[step],
            "look": user.look, "looks": [{"name": n, "price": p, "owned": n in user.looks.split(",")} for n, p in LOOKS.items()]}


def _locked(db: Session, user: User) -> User:
    """The user's row, locked and read again, so two requests at once can't count the same coins twice."""
    return db.scalar(select(User).where(User.id == user.id).with_for_update().execution_options(populate_existing=True))


@router.get("")
def get_coins(user: CurrentUser):
    return _out(user, today_for(user))


@router.post("")
def collect(user: CurrentUser, db: Db):
    user = _locked(db, user)
    today = today_for(user)
    now = _out(user, today)
    if now["collected"]:
        raise HTTPException(409, "You have today's coins already. Come back tomorrow.")
    user.coins, user.coin_run, user.coin_day = user.coins + now["today"], now["run"] + 1, f"{today}"
    db.commit()
    return {**_out(user, today), "got": now["today"]}


@router.put("/look")
def choose(body: Look, user: CurrentUser, db: Db):
    """Use a colour, buying it first if need be."""
    user = _locked(db, user)
    owned = [x for x in user.looks.split(",") if x]
    if body.look and body.look not in owned:
        price = LOOKS[body.look]
        if user.coins < price:
            raise HTTPException(409, f"That costs {price} coins, and you have {user.coins}.")
        user.coins -= price
        user.looks = ",".join([*owned, body.look])
    user.look = body.look
    db.commit()
    return _out(user, today_for(user))
