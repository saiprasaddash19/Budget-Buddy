"""Monthly bills with a due day. Paying one stores a receipt and links it to the bill."""

import calendar
import datetime as dt
from typing import Annotated

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import CurrentUser, Db
from .db import Bill, User, shared_ids, today_for, utcnow
from .money import money
from .receipts import Category, Limit, Month, Payment, ReceiptNew, _own as own_receipt, build_receipt, receipt_out

router = APIRouter(prefix="/api/bills")


class BillIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    amount: Limit | None = None  # empty when it changes every month
    category: Category = "Other"
    payment: Payment = ""
    due_day: int = Field(ge=1, le=31)


class BillNew(BillIn):
    receipt_id: int | None = None  # this month's payment, if it was already saved


class BillPayment(BaseModel):
    month: Month
    receipt: ReceiptNew


def _out(b: Bill) -> dict:
    return {
        "id": b.id,
        "name": b.name,
        "amount": None if b.amount is None else float(b.amount),
        "category": b.category,
        "payment": b.payment,
        "due_day": b.due_day,
        "paid_month": b.paid_for,
        "receipt_id": b.receipt_id,
    }


def _own(db: Session, user: User, bill_id: int, lock: bool = False) -> Bill:
    q = select(Bill).where(Bill.id == bill_id, Bill.user_id.in_(shared_ids(user)))
    b = db.scalar(q.with_for_update(of=Bill) if lock else q)
    if not b:
        raise HTTPException(404, "Bill not found.")
    return b


@router.get("")
def list_bills(user: CurrentUser, db: Db):
    mine = select(Bill).where(Bill.user_id.in_(shared_ids(user))).order_by(Bill.due_day, Bill.id)
    return [_out(b) for b in db.scalars(mine)]


def _fold(line: str) -> str:
    """Calendar lines hold at most 75 bytes; longer ones go on after a line break and a space."""
    out, size = "", 0
    for ch in line:
        n = len(ch.encode())
        if size + n > 74:
            out, size = out + "\r\n ", 1
        out, size = out + ch, size + n
    return out


def as_calendar(rows: list[Bill], currency: str, today: dt.date) -> str:
    """The bills as events that come back every month, with an alert the morning before."""
    esc = lambda s: " ".join(s.split()).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")  # noqa: E731
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Budget Buddy//Bills//EN", "X-WR-CALNAME:Bills"]
    for b in rows:
        start = today.replace(day=min(b.due_day, calendar.monthrange(today.year, today.month)[1]))
        # Day 31 means the last day in shorter months: the last one there is out of 28 to 31.
        days = f"BYMONTHDAY={b.due_day}" if b.due_day <= 28 else f"BYMONTHDAY={','.join(map(str, range(28, b.due_day + 1)))};BYSETPOS=-1"
        lines += ["BEGIN:VEVENT", f"UID:bill-{b.id}@budget-buddy", f"DTSTAMP:{utcnow():%Y%m%dT%H%M%SZ}", f"DTSTART;VALUE=DATE:{start:%Y%m%d}",
                  f"RRULE:FREQ=MONTHLY;{days}", f"SUMMARY:{esc(b.name)} is due",
                  "DESCRIPTION:" + esc("Amount varies" if b.amount is None else money(currency, float(b.amount))), "TRANSP:TRANSPARENT",
                  "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{esc(b.name)} is due tomorrow", "TRIGGER:-PT15H", "END:VALARM", "END:VEVENT"]
    return "\r\n".join(map(_fold, [*lines, "END:VCALENDAR", ""]))


@router.get("/calendar.ics")
def bills_calendar(user: CurrentUser, db: Db):
    rows = db.scalars(select(Bill).where(Bill.user_id.in_(shared_ids(user))).order_by(Bill.due_day, Bill.id)).all()
    return Response(as_calendar(rows, user.currency, today_for(user)), media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="bills.ics"', "Cache-Control": "no-store"})


@router.post("", status_code=201)
def add_bill(body: BillNew, user: CurrentUser, db: Db):
    b = Bill(user_id=user.id, **body.model_dump(exclude={"receipt_id"}))
    if body.receipt_id:
        r = own_receipt(db, user, body.receipt_id)
        if r.date and f"{r.date:%Y-%m}" == f"{today_for(user):%Y-%m}":
            b.paid_month, b.receipt = f"{r.date:%Y-%m}", r
    db.add(b)
    db.commit()
    return _out(b)


@router.put("/{bill_id}")
def update_bill(bill_id: int, body: BillIn, user: CurrentUser, db: Db):
    b = _own(db, user, bill_id)
    for k, v in body.model_dump().items():
        setattr(b, k, v)
    db.commit()
    return _out(b)


@router.delete("/{bill_id}", status_code=204)
def delete_bill(bill_id: int, user: CurrentUser, db: Db):
    db.delete(_own(db, user, bill_id))
    db.commit()


@router.post("/{bill_id}/pay", status_code=201)
def pay_bill(bill_id: int, body: BillPayment, user: CurrentUser, db: Db):
    b = _own(db, user, bill_id, lock=True)  # so a double click can't record it twice
    if b.paid_for == body.month:
        raise HTTPException(409, "This bill is already paid for the month.")
    r = build_receipt(user, body.receipt)
    db.add(r)
    b.paid_month, b.receipt = body.month, r
    db.commit()
    return {"bill": _out(b), "receipt": receipt_out(r)}
