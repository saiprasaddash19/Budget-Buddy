"""Account settings and shared households.

A household is identified by its owner's user id, stored in users.household_id for
every member including the owner. Receipts and bills keep belonging to the person
who added them, and members see each other's. Budgets stay personal.
"""

import secrets
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Annotated

from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, BackgroundTasks, Cookie, HTTPException, Response
from pydantic import AfterValidator, BaseModel, Field, StringConstraints
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import mail, rates
from .auth import COOKIE, PAIR_LIMIT, WINDOW_MINUTES, CurrentUser, Db, EmailOnly, _count, _record, digest, hasher, new_recovery_code, send_link
from .db import Invite, LoginSession, PasswordReset, User, shared_ids, today_for, utcnow
from .hosting import ON_VERCEL
from .receipts import Currency

INVITE_DAYS = 7

router = APIRouter(prefix="/api")


def _zone(v: str) -> str:
    try:
        ZoneInfo(v)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("not a time zone such as Asia/Kolkata") from None
    return v


class Settings(BaseModel):
    """Only the settings that are sent are changed."""

    email_reminders: bool | None = None
    email_budgets: bool | None = None
    email_summary: bool | None = None
    email_weekly: bool | None = None
    carry_over: bool | None = None
    auto_rates: bool | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    currency: Currency | None = None
    rates: dict[Currency, Annotated[float, Field(gt=0, le=1_000_000, allow_inf_nan=False)]] | None = Field(None, max_length=20)
    timezone: Annotated[str, Field(max_length=64), AfterValidator(_zone)] | None = None


class Password(BaseModel):
    password: str = Field(max_length=200)


class NewPassword(Password):
    new: str = Field(min_length=6, max_length=200)


class NewEmail(EmailOnly, Password):
    pass


class Join(BaseModel):
    code: str = Field(max_length=100)


def _account(db: Session, user: User) -> dict:
    people = db.scalars(select(User).where(User.id.in_(shared_ids(user))).order_by(User.id)).all()
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "email_reminders": user.email_reminders,
        "email_budgets": user.email_budgets,
        "email_summary": user.email_summary,
        "email_weekly": user.email_weekly,
        "email_verified": user.email_verified,
        "carry_over": user.carry_over,
        "currency": user.currency,
        "rates": user.rate_map,
        "timezone": user.timezone,
        "auto_rates": user.auto_rates,
        "rates_on": user.rates_on,
        "currencies": rates.known(),
        "has_recovery": bool(user.recovery_hash),
        "mail_ready": mail.configured(),
        "mail_help": "vercel" if ON_VERCEL else "local",  # where the email settings go
        "members": [{"id": u.id, "name": u.name, "email": u.email, "owner": u.id == user.household_id} for u in people],
    }


def _has_others(db: Session, user: User) -> bool:
    return bool(user.household_id) and db.scalar(
        select(User.id).where(User.household_id == user.household_id, User.id != user.id).limit(1)
    ) is not None


@router.get("/account")
def get_account(user: CurrentUser, db: Db):
    return _account(db, user)


@router.put("/account")
def put_account(body: Settings, user: CurrentUser, db: Db):
    sent = body.model_dump(exclude_none=True)
    new_currency = sent.get("currency", user.currency) != user.currency
    given = sent.pop("rates", None)
    if sent.get("email_weekly") and not user.email_weekly:  # from next Monday, not a mail about the week before
        today = today_for(user)
        user.week_mail = f"{today - timedelta(days=today.weekday())}"
    for k, v in sent.items():
        setattr(user, k, v)
    if new_currency:  # rates into the old currency mean nothing in the new one
        user.rates_on = None
        user.set_rates(given or {})
    elif given is not None:
        user.set_rates(given)
    # A new currency, or rates asked for every day: try to fetch them now. Typing them in still works when it fails.
    if user.auto_rates and (new_currency or sent.get("auto_rates")):
        try:
            rates.update(db, user)
        except rates.Unavailable:
            pass
    db.commit()
    return _account(db, user)


@router.post("/account/rates")
def todays_rates(user: CurrentUser, db: Db):
    try:
        rates.update(db, user)
    except rates.Unavailable as e:
        raise HTTPException(502, str(e))
    db.commit()
    return _account(db, user)


def _confirm(db: Session, user: User, password: str) -> None:
    """Ask for the password again, so an unlocked computer isn't enough to take over or delete an account."""
    who = f"confirm {user.id}"
    if _count(db, who) >= PAIR_LIMIT:
        raise HTTPException(429, f"Too many attempts. Wait {WINDOW_MINUTES} minutes.")
    try:
        hasher.verify(user.password_hash, password)
    except VerifyMismatchError:
        _record(db, who)
        raise HTTPException(403, "That is not your current password.")


@router.post("/account/recovery")
def recovery_code(body: Password, user: CurrentUser, db: Db):
    """A new recovery code, replacing the old one. Shown once; only its hash is kept."""
    _confirm(db, user, body.password)
    code, user.recovery_hash = new_recovery_code()
    db.commit()
    return {"code": code}


def _needs_mail() -> None:
    if not mail.configured():
        raise HTTPException(503, "Email isn't set up on this server yet, so no link can be sent.")


@router.post("/account/confirm", status_code=202)
def confirm_email(user: CurrentUser, db: Db, tasks: BackgroundTasks):
    """Send the link that confirms the account's address again."""
    _needs_mail()
    address = user.email
    if user.email_verified:
        raise HTTPException(409, "Your address is confirmed already.")
    send_link(db, user, address, tasks)
    return {"sent_to": address}


@router.post("/account/email", status_code=202)
def change_email(body: NewEmail, user: CurrentUser, db: Db, tasks: BackgroundTasks):
    """Send a link to a new address. The account keeps the old one until the link is opened."""
    _needs_mail()
    _confirm(db, user, body.password)
    if body.email == user.email:
        raise HTTPException(409, "That is your address already.")
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise HTTPException(409, "Another account has that address.")
    send_link(db, user, body.email, tasks)
    return {"sent_to": body.email}


@router.post("/account/password", status_code=204)
def change_password(body: NewPassword, user: CurrentUser, db: Db, rd_session: Annotated[str, Cookie()]):
    """Change the password and sign out everywhere except here."""
    _confirm(db, user, body.password)
    user.password_hash = hasher.hash(body.new)
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id, LoginSession.token_hash != digest(rd_session)))
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    db.commit()


@router.post("/account/delete", status_code=204)
def delete_account(body: Password, user: CurrentUser, db: Db, response: Response):
    """Remove the account and everything in it for good. Ends the household if the owner leaves."""
    _confirm(db, user, body.password)
    if user.household_id == user.id:
        db.execute(update(User).where(User.household_id == user.id).values(household_id=None))
    db.execute(delete(User).where(User.id == user.id))  # every other table cascades from users
    db.commit()
    response.delete_cookie(COOKIE)


@router.post("/household/invite", status_code=201)
def invite(user: CurrentUser, db: Db):
    """Create a code that lets people join for a week. It replaces the previous code."""
    if user.household_id not in (None, user.id):
        raise HTTPException(403, "Only the person who started the household can invite others.")
    code = secrets.token_urlsafe(12)
    user.household_id = user.id
    db.execute(delete(Invite).where(Invite.household_id == user.id))
    db.add(Invite(token_hash=digest(code), household_id=user.id, expires_at=utcnow() + timedelta(days=INVITE_DAYS)))
    db.commit()
    return {"code": code, "days": INVITE_DAYS}


@router.post("/household/join")
def join(body: Join, user: CurrentUser, db: Db):
    home = db.scalar(select(Invite.household_id).where(
        Invite.token_hash == digest(body.code.strip()), Invite.expires_at > utcnow()))
    # Lock the owner, so a household can't be closed while someone is joining it.
    owner = home and db.scalar(select(User).where(User.id == home).with_for_update())
    if not owner or owner.household_id != owner.id:
        raise HTTPException(404, "That code is not valid or has expired. Ask for a new one.")
    if owner.id == user.id:
        raise HTTPException(409, "This is your own code. Give it to the person you want to add.")
    if _has_others(db, user):
        raise HTTPException(409, "Leave your current household first.")
    db.execute(delete(Invite).where(Invite.household_id == user.id))
    user.household_id = owner.id
    db.commit()
    return _account(db, user)


@router.post("/household/leave")
def leave(user: CurrentUser, db: Db):
    """Members leave on their own; when the owner leaves, the household ends for everyone."""
    if user.household_id == user.id:
        db.scalar(select(User.id).where(User.id == user.id).with_for_update())
        db.execute(delete(Invite).where(Invite.household_id == user.id))
        db.execute(update(User).where(User.household_id == user.id).values(household_id=None))
    else:
        user.household_id = None
    db.commit()
    db.refresh(user)
    return _account(db, user)


@router.delete("/household/members/{member_id}")
def remove_member(member_id: int, user: CurrentUser, db: Db):
    if user.household_id != user.id or member_id == user.id:
        raise HTTPException(403, "Only the person who started the household can remove others.")
    # The old code stops working too, so a removed person can't simply rejoin with it.
    db.execute(delete(Invite).where(Invite.household_id == user.id))
    db.execute(update(User).where(User.id == member_id, User.household_id == user.id).values(household_id=None))
    db.commit()
    return _account(db, user)
