"""A reminder every 12 hours to add what was spent, as a notification on the user's devices
(Web Push, which arrives when the site is closed) and, for those who ask, by email.

The keys that sign notifications are made on first use and kept in the database, so there is
nothing to set up. On Vercel the two daily jobs in vercel.json send the reminders."""

import base64
import datetime as dt
import hashlib
import json
import logging
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from pywebpush import WebPushException, webpush
from requests import RequestException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import mail
from .auth import CurrentUser, Db
from .db import AppKey, PushDevice, Receipt, User, utcnow

HOURS = 12
APART = dt.timedelta(hours=10)  # never two closer than this; less than 12 because scheduled jobs can run late
LOCAL_HOURS = (9, 21)  # when the server on your own computer sends them
MAX_DEVICES = 5
# Only the browsers' own notification services, so nobody can make the server call other addresses.
PUSH_HOSTS = ("fcm.googleapis.com", "push.services.mozilla.com", "push.apple.com", "notify.windows.com")
TITLE = "Spent anything? Add it now"

log = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/api/nudges")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def private_key(db: Session) -> str:
    row = db.get(AppKey, "vapid")
    if not row:
        number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
        try:
            db.add(AppKey(name="vapid", value=_b64(number.to_bytes(32, "big"))))
            db.commit()
        except IntegrityError:  # another copy of the server made one first
            db.rollback()
        row = db.get(AppKey, "vapid")
    return row.value


def public_key(db: Session) -> str:
    number = int.from_bytes(base64.urlsafe_b64decode(private_key(db) + "="), "big")
    point = ec.derive_private_key(number, ec.SECP256R1()).public_key()
    return _b64(point.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))


def push(db: Session, device: PushDevice, title: str, body: str) -> bool:
    url = mail.public_url()
    try:
        webpush(
            {"endpoint": device.endpoint, "keys": {"p256dh": device.p256dh, "auth": device.auth}},
            json.dumps({"title": title, "body": body}),
            vapid_private_key=private_key(db),
            vapid_claims={"sub": url if url.startswith("https://") else "mailto:admin@example.com"},
            ttl=HOURS * 3600, timeout=10,
        )
        return True
    except WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):  # the browser dropped this subscription
            db.delete(device)
        log.warning("Notification not delivered (%s)", status or type(e).__name__)
    except (RequestException, ValueError) as e:
        log.warning("Notification not delivered (%s)", type(e).__name__)
    return False


def message(added: int) -> str:
    if added:
        return f"You added {added} spend{'' if added == 1 else 's'} in the last {HOURS} hours. Anything else?"
    return f"Nothing added in the last {HOURS} hours. It takes a few seconds."


def send_nudges(db: Session, now: dt.datetime | None = None) -> int:
    """Remind everyone who asked and wasn't reminded lately. Returns how many people were reached."""
    now, sent = now or utcnow(), 0
    wants = select(User).where(User.nudge_email & User.email_verified | User.id.in_(select(PushDevice.user_id))).order_by(User.id)
    for user_id in [u.id for u in db.scalars(wants)]:
        u = db.scalar(select(User).where(User.id == user_id).with_for_update())  # so it isn't sent twice
        if u.nudged_at and now - u.nudged_at < APART:
            db.commit()
            continue
        body = message(db.scalar(select(func.count()).select_from(Receipt).where(
            Receipt.user_id == u.id, Receipt.deleted_at.is_(None), Receipt.created_at >= now - dt.timedelta(hours=HOURS))))
        reached = [push(db, d, TITLE, body) for d in db.scalars(select(PushDevice).where(PushDevice.user_id == u.id)).all()]
        if u.nudge_email and u.email_verified and mail.configured():
            reached.append(mail.try_send(u.email, TITLE, f"{body}\n\nAdd it here: {mail.public_url()}/?add=spend\n"
                                                        "You can turn these off on the Account page."))
        if any(reached):
            u.nudged_at, sent = now, sent + 1
        db.commit()
    return sent


class Keys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=200)
    auth: str = Field(min_length=1, max_length=100)


class Subscription(BaseModel):
    endpoint: str = Field(min_length=1, max_length=1000)
    keys: Keys


class Endpoint(BaseModel):
    endpoint: str = Field(min_length=1, max_length=1000)


class Choice(BaseModel):
    email: bool


def _hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()


def _out(db: Session, user: User) -> dict:
    return {"email": user.nudge_email, "mail_ready": mail.configured(), "public_key": public_key(db),
            "devices": db.scalar(select(func.count()).select_from(PushDevice).where(PushDevice.user_id == user.id))}


@router.get("")
def get_nudges(user: CurrentUser, db: Db):
    return _out(db, user)


@router.put("")
def put_nudges(body: Choice, user: CurrentUser, db: Db):
    user.nudge_email = body.email
    db.commit()
    return _out(db, user)


@router.post("/devices", status_code=201)
def add_device(body: Subscription, user: CurrentUser, db: Db):
    url = urlsplit(body.endpoint)
    host = url.hostname or ""
    if url.scheme != "https" or not any(host == h or host.endswith("." + h) for h in PUSH_HOSTS):
        raise HTTPException(422, "This browser's notification service isn't supported.")
    db.execute(delete(PushDevice).where(PushDevice.id == _hash(body.endpoint)))  # it may have been someone else's
    old = db.scalars(select(PushDevice).where(PushDevice.user_id == user.id).order_by(PushDevice.created_at)).all()
    for d in old[:max(0, len(old) - MAX_DEVICES + 1)]:
        db.delete(d)
    db.add(PushDevice(id=_hash(body.endpoint), user_id=user.id, endpoint=body.endpoint, **body.keys.model_dump()))
    db.commit()
    return _out(db, user)


@router.post("/devices/remove")
def remove_device(body: Endpoint, user: CurrentUser, db: Db):
    db.execute(delete(PushDevice).where(PushDevice.id == _hash(body.endpoint), PushDevice.user_id == user.id))
    db.commit()
    return _out(db, user)


@router.post("/test")
def test_device(body: Endpoint, user: CurrentUser, db: Db):
    d = db.get(PushDevice, _hash(body.endpoint))
    if not d or d.user_id != user.id:
        raise HTTPException(404, "Turn notifications on for this device first.")
    ok = push(db, d, TITLE, "This is how your reminder will look.")
    db.commit()
    if not ok:
        raise HTTPException(502, "The notification could not be sent. Turn it off and on again.")
    return {"sent": True}
