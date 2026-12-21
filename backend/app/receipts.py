"""Receipt and budget storage. Receipts are scoped to the user's household (just the
user when not sharing); budgets are always personal."""

import base64
import binascii
import datetime as dt
import json
import re
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, WithJsonSchema, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .auth import CurrentUser, Db
from .db import Budget, CategoryBudget, Receipt, User, shared_ids, utcnow, today_for
from .extract import CATEGORIES, MAX_AMOUNT, MAX_ITEMS, PAYMENTS, UNSURE, currency_symbol
from .money import Totals, share

ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf"}
MAX_BYTES = 3 * 1024 * 1024  # Vercel takes 4.5 MB in one request, and base64 adds a third
TRASH_DAYS = 30
MAX_TAGS = 10
MAX_SPLITS = 20
CARRY_MOST = 0.3  # going over a budget takes at most this part off the next month

router = APIRouter(prefix="/api")
Amount = Annotated[float, Field(ge=-MAX_AMOUNT, le=MAX_AMOUNT, allow_inf_nan=False)]
Limit = Annotated[float, Field(ge=0.01, le=MAX_AMOUNT, allow_inf_nan=False)]


def _one_of(allowed: list[str], what: str):
    def check(v: str) -> str:
        if v not in allowed:
            raise ValueError(f"unknown {what}")
        return v

    return Annotated[str, AfterValidator(check), WithJsonSchema({"type": "string", "enum": allowed})]


Category = _one_of(CATEGORIES, "category")
Payment = _one_of(["", *PAYMENTS], "payment method")
PaidBy = _one_of(PAYMENTS, "payment method")
Unsure = _one_of(UNSURE, "field")
Currency = Annotated[str, Field(min_length=1, max_length=8), AfterValidator(currency_symbol)]
Month = Annotated[str, Field(pattern=r"^\d{4}-\d{2}$")]


class Item(BaseModel):
    """One line of a bill. amount is the total for the line, not the price of one."""

    name: str = Field(min_length=1, max_length=200)
    qty: float = Field(1, gt=0, le=1_000_000, allow_inf_nan=False)
    amount: Amount | None = None


class Split(BaseModel):
    """Someone's part of a bill that the user paid."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    amount: Limit
    paid: bool = Field(False, description="true once they have paid it back")


def check_splits(total: float | None, splits: list[Split]) -> None:
    if splits and (total is None or sum(s.amount for s in splits) > total + 0.005):
        raise ValueError("the parts of other people add up to more than the total")


class ReceiptIn(BaseModel):
    date: dt.date | None = None
    vendor: str = Field("", max_length=200)
    total: Amount | None = None
    tax: Amount | None = None
    currency: Currency = "₹"
    category: Category = "Other"
    payment: Payment = ""
    confidence: float = Field(0, ge=0, le=1)
    reviewed: bool = False
    note: str = Field("", max_length=1000)
    tags: list[Annotated[str, Field(max_length=30)]] = Field([], max_length=MAX_TAGS)
    items: list[Item] = Field([], max_length=MAX_ITEMS)
    unsure: list[Unsure] = Field([], max_length=len(UNSURE))
    keep_until: dt.date | None = None
    splits: list[Split] = Field([], max_length=MAX_SPLITS)

    @field_validator("tags")
    @classmethod
    def tidy_tags(cls, v: list[str]) -> list[str]:
        if any("," in t for t in v):
            raise ValueError("tags cannot contain commas")
        return list({t.strip().lower(): t.strip() for t in v if t.strip()}.values())

    @model_validator(mode="after")
    def fair(self):
        check_splits(self.total, self.splits)
        return self

    def columns(self) -> dict:
        # Once the user has checked a receipt, nothing on it is unsure any more.
        return {**self.model_dump(exclude={"image"}), "tags": ",".join(self.tags), "items": json_list(self.items), "splits": json_list(self.splits),
                "unsure": "" if self.reviewed else ",".join(dict.fromkeys(self.unsure))}


def json_list(rows: list[BaseModel]) -> str | None:
    return json.dumps([x.model_dump() for x in rows], ensure_ascii=False) if rows else None


class ReceiptNew(ReceiptIn):
    image: str | None = Field(None, description="data: URL", max_length=MAX_BYTES * 4 // 3 + 100)


class Import(BaseModel):
    receipts: list[ReceiptIn] = Field(min_length=1, max_length=2000)


class Bulk(BaseModel):
    """One change applied to many receipts. value is the category, payment method or tag."""

    ids: list[int] = Field(min_length=1, max_length=2000)
    action: Literal["category", "payment", "tag", "delete", "restore"]
    value: str = Field("", max_length=30)

    @model_validator(mode="after")
    def check_value(self):
        if self.action == "category" and self.value not in CATEGORIES:
            raise ValueError("unknown category")
        if self.action == "payment" and self.value not in ["", *PAYMENTS]:
            raise ValueError("unknown payment method")
        if self.action == "tag" and (not self.value.strip() or "," in self.value):
            raise ValueError("not a usable tag")
        return self


class Alert(BaseModel):
    m: Month
    l: Literal[80, 100]  # noqa: E741


class BudgetPlan(BaseModel):
    limits: dict[PaidBy, Limit] = {}
    alerted: dict[str, Alert] = {}
    cat_limits: dict[Category, Limit] = {}
    cat_alerted: dict[str, Alert] = {}
    when: Literal["new", "daily", "30", "120"] = "new"
    last: str = Field("", max_length=40)


def receipt_out(r: Receipt) -> dict:
    return {
        "id": r.id,
        "user_id": r.user_id,
        "date": r.date,
        "vendor": r.vendor,
        "total": None if r.total is None else float(r.total),
        "tax": None if r.tax is None else float(r.tax),
        "currency": r.currency,
        "category": r.category,
        "payment": r.payment,
        "confidence": r.confidence,
        "reviewed": r.reviewed,
        "note": r.note,
        "tags": r.tags.split(",") if r.tags else [],
        "items": json.loads(r.items) if r.items else [],
        "unsure": r.unsure.split(",") if r.unsure else [],
        "keep_until": r.keep_until,
        "splits": json.loads(r.splits) if r.splits else [],
        "pdf": r.image_type == "application/pdf",
        "image": f"/api/receipts/{r.id}/image?v={int(r.created_at.timestamp())}" if r.image_type else None,
    }


def _own(db: Session, user: User, receipt_id: int, trashed: bool = False) -> Receipt:
    r = db.scalar(select(Receipt).where(Receipt.id == receipt_id, Receipt.user_id.in_(shared_ids(user))))
    if not r or (r.deleted_at and not trashed):
        raise HTTPException(404, "Receipt not found.")
    return r


def sniff(data: bytes) -> str | None:
    """The file's real type, whatever its name or the browser says."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    for start, kind in ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"GIF8", "image/gif"), (b"%PDF-", "application/pdf")):
        if data.startswith(start):
            return kind
    return None


def check_file(media_type: str, data: bytes) -> None:
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "The file is larger than 3 MB.")
    if media_type == "application/pdf" and b"%PDF-" not in data[:1024]:
        raise HTTPException(422, "That file is not a readable PDF.")


def _decode_image(url: str) -> tuple[str, bytes]:
    m = re.match(r"data:([\w/+.-]+);base64,", url)
    if not m or m.group(1) not in ALLOWED_TYPES:
        raise HTTPException(415, "Only photos and PDFs can be stored.")
    try:
        data = base64.b64decode(url[m.end():], validate=True)
    except binascii.Error:
        raise HTTPException(422, "The file could not be decoded.")
    check_file(m.group(1), data)
    return m.group(1), data


def build_receipt(user: User, body: ReceiptNew) -> Receipt:
    r = Receipt(user_id=user.id, **body.columns())
    if body.image:
        r.image_type, r.image = _decode_image(body.image)
    return r


@router.get("/receipts")
def list_receipts(user: CurrentUser, db: Db):
    mine = select(Receipt).where(Receipt.user_id.in_(shared_ids(user)), Receipt.deleted_at.is_(None))
    return [receipt_out(r) for r in db.scalars(mine.order_by(Receipt.id.desc()))]


# The fixed paths come before /receipts/{receipt_id}, which would otherwise match them.
@router.get("/receipts/trash")
def list_trash(user: CurrentUser, db: Db):
    shared = Receipt.user_id.in_(shared_ids(user))
    db.execute(delete(Receipt).where(shared, Receipt.deleted_at < utcnow() - dt.timedelta(days=TRASH_DAYS))
               .execution_options(synchronize_session=False))
    db.commit()
    rows = db.scalars(select(Receipt).where(shared, Receipt.deleted_at.is_not(None)).order_by(Receipt.deleted_at.desc(), Receipt.id.desc()))
    return [{**receipt_out(r), "days_left": max(0, TRASH_DAYS - (utcnow() - r.deleted_at).days)} for r in rows]


@router.delete("/receipts/trash", status_code=204)
def empty_trash(user: CurrentUser, db: Db):
    db.execute(delete(Receipt).where(Receipt.user_id.in_(shared_ids(user)), Receipt.deleted_at.is_not(None))
               .execution_options(synchronize_session=False))
    db.commit()


@router.post("/receipts/import", status_code=201)
def import_receipts(body: Import, user: CurrentUser, db: Db):
    """Add many receipts at once; either all of them are stored or none."""
    rows = [Receipt(user_id=user.id, **r.columns()) for r in body.receipts]
    db.add_all(rows)
    db.commit()
    return {"added": len(rows)}


@router.post("/receipts/bulk")
def bulk(body: Bulk, user: CurrentUser, db: Db):
    """Change every listed receipt the user can see, or none if one can't take the change."""
    in_trash = Receipt.deleted_at.is_not(None) if body.action == "restore" else Receipt.deleted_at.is_(None)
    rows = db.scalars(select(Receipt).where(
        Receipt.id.in_(body.ids), Receipt.user_id.in_(shared_ids(user)), in_trash)).all()
    for r in rows:
        if body.action in ("category", "payment"):
            setattr(r, body.action, body.value)
        elif body.action == "tag":
            tags, new = (r.tags.split(",") if r.tags else []), body.value.strip()
            if new.lower() not in (t.lower() for t in tags):
                if len(tags) >= MAX_TAGS:
                    raise HTTPException(422, f"{r.vendor or 'A receipt'} already has {MAX_TAGS} tags.")
                r.tags = ",".join([*tags, new])
        else:
            r.deleted_at = utcnow() if body.action == "delete" else None
    db.commit()
    return [receipt_out(r) for r in rows]


class Settle(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    currency: Currency


def settle_with(db: Session, user: User, name: str, currency: str) -> list[Receipt]:
    """Mark everything this person owes the user in this currency as paid back."""
    done = []
    for r in db.scalars(select(Receipt).where(Receipt.user_id == user.id, Receipt.deleted_at.is_(None), Receipt.currency == currency,
                                              Receipt.splits.is_not(None)).with_for_update()):
        splits = json.loads(r.splits)
        theirs = [s for s in splits if not s["paid"] and s["name"].lower() == name.strip().lower()]
        if theirs:
            for s in theirs:
                s["paid"] = True
            r.splits = json.dumps(splits, ensure_ascii=False)
            done.append(r)
    db.commit()
    return done


@router.post("/receipts/settle")
def settle(body: Settle, user: CurrentUser, db: Db):
    return {"receipts": len(settle_with(db, user, body.name, body.currency))}


@router.post("/receipts", status_code=201)
def add_receipt(body: ReceiptNew, user: CurrentUser, db: Db):
    r = build_receipt(user, body)
    db.add(r)
    db.commit()
    return receipt_out(r)


@router.put("/receipts/{receipt_id}")
def update_receipt(receipt_id: int, body: ReceiptIn, user: CurrentUser, db: Db):
    r = _own(db, user, receipt_id)
    for k, v in body.columns().items():
        setattr(r, k, v)
    db.commit()
    return receipt_out(r)


@router.delete("/receipts/{receipt_id}", status_code=204)
def delete_receipt(receipt_id: int, user: CurrentUser, db: Db):
    """Move to the trash. list_trash removes it for good after TRASH_DAYS."""
    _own(db, user, receipt_id).deleted_at = utcnow()
    db.commit()


@router.get("/receipts/{receipt_id}/image")
def receipt_image(receipt_id: int, user: CurrentUser, db: Db):
    r = _own(db, user, receipt_id, trashed=True)
    if not r.image_type:
        raise HTTPException(404, "This receipt has no image.")
    return Response(
        r.image, media_type=r.image_type,
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


def _limits(db: Session, user: User, table, key: str) -> tuple[dict, dict]:
    rows = db.scalars(select(table).where(table.user_id == user.id)).all()
    return (
        {getattr(b, key): float(b.monthly_limit) for b in rows},
        {getattr(b, key): {"m": b.alert_month, "l": b.alert_level} for b in rows if b.alert_month},
    )


def carried(db: Session, user: User, today: dt.date | None = None) -> dict[str, dict[str, float]]:
    """What going over a budget last month takes off it this month, by payment method and category.
    Only for budgets that were already set last month, and never more than CARRY_MOST of the limit."""
    out = {"payment": {}, "category": {}}
    if not user.carry_over:
        return out
    today = today or today_for(user)
    end = today.replace(day=1) - dt.timedelta(days=1)
    rows = db.scalars(select(Receipt).where(Receipt.user_id.in_(shared_ids(user)), Receipt.deleted_at.is_(None), Receipt.date.between(end.replace(day=1), end))).all()
    for table, key in ((Budget, "payment"), (CategoryBudget, "category")):
        for b in db.scalars(select(table).where(table.user_id == user.id)):
            if b.since and b.since > f"{end:%Y-%m}":
                continue
            spent = Totals(user)
            for r in rows:
                if getattr(r, key) == getattr(b, key):
                    spent.add(r.currency, share(r))
            over = spent.total - float(b.monthly_limit)
            if over >= 0.01:
                out[key][getattr(b, key)] = round(min(over, float(b.monthly_limit) * CARRY_MOST), 2)
    return out


def budget_use(db: Session, user: User, today: dt.date | None = None) -> list[dict]:
    """Every budget this month: its limit less what last month took off, and what was spent (a Totals)."""
    today = today or today_for(user)
    start = today.replace(day=1)
    end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    rows = db.scalars(select(Receipt).where(Receipt.user_id.in_(shared_ids(user)), Receipt.deleted_at.is_(None), Receipt.date.between(start, end))).all()
    taken, out = carried(db, user, today), []
    for table, key in ((Budget, "payment"), (CategoryBudget, "category")):
        for b in db.scalars(select(table).where(table.user_id == user.id)):
            name, spent = getattr(b, key), Totals(user)
            for r in rows:
                if getattr(r, key) == name:
                    spent.add(r.currency, share(r))
            off = taken[key].get(name, 0)
            out.append({"kind": key, "name": name, "limit": round(float(b.monthly_limit) - off, 2), "taken_off": off, "spent": spent})
    return out


def _plan(db: Session, user: User) -> dict:
    limits, alerted = _limits(db, user, Budget, "payment")
    cat_limits, cat_alerted = _limits(db, user, CategoryBudget, "category")
    return {
        "limits": limits, "alerted": alerted, "cat_limits": cat_limits, "cat_alerted": cat_alerted,
        "when": user.remind_when, "last": user.remind_last, "carried": carried(db, user),
    }


@router.get("/budget")
def get_budget(user: CurrentUser, db: Db):
    return _plan(db, user)


@router.put("/budget")
def put_budget(body: BudgetPlan, user: CurrentUser, db: Db):
    # Lock the user row so two saves at once can't interleave their delete and insert.
    db.refresh(user, with_for_update=True)
    user.remind_when, user.remind_last = body.when, body.last
    for table, key, limits, alerted in (
        (Budget, "payment", body.limits, body.alerted),
        (CategoryBudget, "category", body.cat_limits, body.cat_alerted),
    ):
        since = {getattr(b, key): b.since for b in db.scalars(select(table).where(table.user_id == user.id))}
        db.execute(delete(table).where(table.user_id == user.id))
        for name, limit in limits.items():
            a = alerted.get(name)
            db.add(table(user_id=user.id, monthly_limit=limit, alert_month=a.m if a else None, alert_level=a.l if a else None,
                         since=since[name] if name in since else f"{today_for(user):%Y-%m}", **{key: name}))
    db.commit()
    return _plan(db, user)
