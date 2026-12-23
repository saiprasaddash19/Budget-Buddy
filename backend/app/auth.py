"""Accounts: argon2 password hashes, server-side sessions in an HttpOnly cookie,
limits on password guessing, password reset by email, and confirming email addresses."""

import hashlib
import secrets
from datetime import timedelta
from typing import Annotated, Literal

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import mail
from .db import Attempt, EmailLink, LoginSession, PasswordReset, User, get_db, utcnow
from .hosting import ON_VERCEL, client_ip
from .rates import KNOWN

COOKIE = "rd_session"
SESSION_DAYS = 7
RESET_MINUTES = 30
CONFIRM_DAYS = 3
CONFIRM_LIMIT = 3  # confirmation emails per account and window
WINDOW_MINUTES = 15
# Failures allowed per window: for one address from one place, from one place, and for one address from anywhere.
PAIR_LIMIT, IP_LIMIT, EMAIL_LIMIT = 5, 30, 50
RESET_IP_LIMIT, RESET_EMAIL_LIMIT = 10, 3
SIGNUP_LIMIT = 10  # new accounts from one place

router = APIRouter(prefix="/api")
hasher = PasswordHasher()
Db = Annotated[Session, Depends(get_db)]


class EmailOnly(BaseModel):
    email: str = Field(max_length=255, pattern=r"^\s*[^@\s]+@[^@\s]+\s*$")

    @field_validator("email")
    @classmethod
    def normalise(cls, v: str) -> str:
        return v.strip().lower()


class Login(EmailOnly):
    password: str = Field(min_length=6, max_length=200)


class NewPassword(BaseModel):
    token: str = Field(max_length=100)
    password: str = Field(min_length=6, max_length=200)


class Token(BaseModel):
    token: str = Field(max_length=100)


class Recover(Login):
    code: str = Field(max_length=60)


class Signup(Login):
    name: str = Field("", max_length=100)
    currency: Literal[tuple(KNOWN)] = "₹"  # chosen on the sign-up form; any other one can be set on the account page


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_recovery_code() -> tuple[str, str]:
    """(code, hash). 100 random bits, in letters and digits that are not mistaken for each other."""
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(20))
    return "-".join(code[n:n + 5] for n in range(0, 20, 5)), digest(code)


def _count(db: Session, who: str) -> int:
    since = utcnow() - timedelta(minutes=WINDOW_MINUTES)
    return db.scalar(select(func.count()).where(Attempt.who == digest(who), Attempt.at > since))


def _record(db: Session, *whos: str) -> None:
    db.execute(delete(Attempt).where(Attempt.at <= utcnow() - timedelta(minutes=WINDOW_MINUTES)))
    db.add_all(Attempt(who=digest(w)) for w in whos)
    db.commit()


def current_user(db: Db, rd_session: Annotated[str | None, Cookie()] = None) -> User:
    user = rd_session and db.scalar(
        select(User)
        .join(LoginSession, LoginSession.user_id == User.id)
        .where(LoginSession.token_hash == digest(rd_session), LoginSession.expires_at > utcnow())
    )
    if not user:
        raise HTTPException(401, "Please sign in.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def send_link(db: Session, user: User, address: str, tasks: BackgroundTasks) -> None:
    """Email a link that confirms this address: the account's own, or a new one it should change to.
    Commits, and on Vercel gives up the database connection, so call it last."""
    who = f"confirm-mail {user.id}"
    if _count(db, who) >= CONFIRM_LIMIT:
        raise HTTPException(429, f"Too many emails. Wait {WINDOW_MINUTES} minutes, and look in your spam folder too.")
    token, new = secrets.token_urlsafe(32), address != user.email
    db.execute(delete(EmailLink).where(EmailLink.expires_at <= utcnow()))
    if new:  # only the address asked for last can still become the account's
        db.execute(delete(EmailLink).where(EmailLink.user_id == user.id, EmailLink.email != user.email))
    db.add(EmailLink(token_hash=digest(token), user_id=user.id, email=address, expires_at=utcnow() + timedelta(days=CONFIRM_DAYS)))
    _record(db, who)
    link = f"{mail.public_url()}/#verify={token}"  # after the #, like reset links
    title = "Confirm your new email address" if new else "Confirm your email address"
    lines = [f"This lets Budget Buddy use {address}" + (" for your account instead of the old address." if new else " for reminders and summaries.")]
    if new:
        lines.append("Open the link in a browser where you are signed in.")
    foot = f"The link works for {CONFIRM_DAYS} days. If you didn't ask for this, ignore this email."
    message = (address, title, "\n".join([*lines, "", link, "", foot]), mail.page(title, lines, ("Confirm this address", link), foot))
    if ON_VERCEL:  # it may stop the server as soon as the answer is sent
        db.close()
        mail.try_send(*message)
    else:
        tasks.add_task(mail.try_send, *message)


def _start_session(db: Session, user: User, request: Request, response: Response) -> dict:
    token = secrets.token_urlsafe(32)
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id, LoginSession.expires_at <= utcnow()))
    db.add(LoginSession(token_hash=digest(token), user_id=user.id, expires_at=utcnow() + timedelta(days=SESSION_DAYS)))
    db.commit()
    response.set_cookie(
        COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=ON_VERCEL or request.url.scheme == "https"
    )
    return {"email": user.email, "name": user.name}


@router.post("/signup", status_code=201)
def signup(body: Signup, db: Db, request: Request, response: Response, tasks: BackgroundTasks):
    place = f"signup {client_ip(request)}"
    if _count(db, place) >= SIGNUP_LIMIT:
        raise HTTPException(429, f"Too many new accounts from here. Wait {WINDOW_MINUTES} minutes.")
    _record(db, place)
    user = User(
        email=body.email,
        name=body.name.strip() or body.email.split("@")[0][:100],
        currency=body.currency,
        password_hash=hasher.hash(body.password),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "That email already has an account. Use Sign in.")
    out = _start_session(db, user, request, response)
    if mail.configured():
        send_link(db, user, user.email, tasks)
    return out


@router.post("/login")
def login(body: Login, db: Db, request: Request, response: Response):
    ip = client_ip(request)
    pair = f"login {body.email} {ip}"
    limits = {pair: PAIR_LIMIT, f"login-ip {ip}": IP_LIMIT, f"login-email {body.email}": EMAIL_LIMIT}
    if any(_count(db, who) >= limit for who, limit in limits.items()):
        raise HTTPException(429, f"Too many attempts. Wait {WINDOW_MINUTES} minutes, or reset your password.")
    user = db.scalar(select(User).where(User.email == body.email))
    try:
        if not user:
            raise VerifyMismatchError
        hasher.verify(user.password_hash, body.password)
    except VerifyMismatchError:
        _record(db, *limits)
        raise HTTPException(401, "Email or password is incorrect.")
    db.execute(delete(Attempt).where(Attempt.who == digest(pair)))
    return _start_session(db, user, request, response)


@router.post("/logout", status_code=204)
def logout(db: Db, response: Response, rd_session: Annotated[str | None, Cookie()] = None):
    if rd_session:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == digest(rd_session)))
        db.commit()
    response.delete_cookie(COOKIE)


@router.get("/me")
def me(user: CurrentUser):
    return {"email": user.email, "name": user.name}


@router.post("/verify")
def verify(body: Token, db: Db, tasks: BackgroundTasks, rd_session: Annotated[str | None, Cookie()] = None):
    """Open a link from send_link. Confirming the account's own address works in any browser. Changing the
    address needs one that is signed in: a mistyped address belongs to a stranger, who would otherwise
    get the account, because password resets go to the new address."""
    row = db.scalar(select(EmailLink).where(EmailLink.token_hash == digest(body.token), EmailLink.expires_at > utcnow()).with_for_update())
    if not row:
        raise HTTPException(400, "This link has expired or was already used. You can ask for a new one on the account page.")
    user, old, new = db.get(User, row.user_id), None, row.email
    if new != user.email:
        if not rd_session or not db.scalar(select(LoginSession.user_id).where(
                LoginSession.token_hash == digest(rd_session), LoginSession.user_id == user.id, LoginSession.expires_at > utcnow())):
            raise HTTPException(403, "Sign in to the account whose address you are changing, and it is finished then.")
        old = user.email
        db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))  # those went to the old address
        db.execute(delete(EmailLink).where(EmailLink.user_id == user.id))
        user.email = new
    else:
        db.delete(row)
    user.email_verified = True
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Another account has that address by now.")
    if old:
        message = (old, "Your Budget Buddy address was changed", f"Your account now uses {new}, and emails go there from now on.\n\n"
                   "If this wasn't you, contact the person who runs the site.")
        if ON_VERCEL:
            db.close()
            mail.try_send(*message)
        else:
            tasks.add_task(mail.try_send, *message)
    return {"email": new, "changed": bool(old)}


@router.post("/forgot", status_code=202)
def forgot(body: EmailOnly, db: Db, request: Request, tasks: BackgroundTasks):
    """Email a reset link. The answer is the same whether or not the account exists."""
    by_ip, by_email = f"reset-ip {client_ip(request)}", f"reset-email {body.email}"
    if _count(db, by_ip) >= RESET_IP_LIMIT:
        raise HTTPException(429, f"Too many requests. Try again in {WINDOW_MINUTES} minutes.")
    allowed = _count(db, by_email) < RESET_EMAIL_LIMIT
    _record(db, by_ip, by_email)
    user = db.scalar(select(User).where(User.email == body.email))
    if user and allowed:
        token = secrets.token_urlsafe(32)
        db.execute(delete(PasswordReset).where(PasswordReset.expires_at <= utcnow()))
        db.add(PasswordReset(token_hash=digest(token), user_id=user.id, expires_at=utcnow() + timedelta(minutes=RESET_MINUTES)))
        db.commit()
        # After the # so the token never reaches a server log or another site.
        link = f"{mail.public_url()}/#reset={token}"
        message = (user.email, "Reset your Budget Buddy password",
                   f"Open this link to choose a new password. It works once, for {RESET_MINUTES} minutes:\n\n{link}\n\n"
                   "If you didn't ask for this, ignore this email. Your password has not changed.")
        if ON_VERCEL:  # it may stop the server as soon as the answer is sent
            db.close()
            mail.try_send(*message)
        else:
            tasks.add_task(mail.try_send, *message)
    return {"mail_ready": mail.configured()}


@router.post("/reset", status_code=204)
def reset(body: NewPassword, db: Db, request: Request):
    row = db.scalar(select(PasswordReset).where(
        PasswordReset.token_hash == digest(body.token), PasswordReset.expires_at > utcnow()).with_for_update())
    if not row:
        raise HTTPException(400, "This reset link has expired or was already used. Ask for a new one.")
    user = db.get(User, row.user_id)
    user.email_verified = True  # the link came by email
    _set_password(db, user, body.password, request)


def _set_password(db: Session, user: User, password: str, request: Request) -> None:
    user.password_hash = hasher.hash(password)
    # Sign out everywhere, drop other reset links, and lift any lock on this address.
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    ip = client_ip(request)
    db.execute(delete(Attempt).where(Attempt.who.in_([digest(f"login-email {user.email}"), digest(f"login {user.email} {ip}")])))
    db.commit()


@router.post("/recover", status_code=204)
def recover(body: Recover, db: Db, request: Request):
    """Set a new password with the recovery code, for when email isn't set up or the address is lost.
    The code works once. Guesses count like failed sign-ins, and a wrong address looks like a wrong code."""
    ip = client_ip(request)
    limits = {f"recover {body.email} {ip}": PAIR_LIMIT, f"recover-ip {ip}": IP_LIMIT, f"recover-email {body.email}": EMAIL_LIMIT}
    if any(_count(db, who) >= limit for who, limit in limits.items()):
        raise HTTPException(429, f"Too many attempts. Wait {WINDOW_MINUTES} minutes.")
    code = "".join(ch for ch in body.code.upper() if ch.isalnum())
    user = db.scalar(select(User).where(User.email == body.email).with_for_update())
    if not user or not user.recovery_hash or not secrets.compare_digest(user.recovery_hash, digest(code)):
        _record(db, *limits)
        raise HTTPException(400, "That email and recovery code don't belong together.")
    user.recovery_hash = None
    _set_password(db, user, body.password, request)
