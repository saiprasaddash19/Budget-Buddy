"""Download everything as one ZIP file: a spreadsheet, all photos and the rest as JSON."""

import csv
import datetime as dt
import io
import json
import re
import zipfile

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import bills, goals, investments, month, year
from .auth import CurrentUser, Db
from .db import Bill, Goal, Income, Receipt, User, get_engine, shared_ids
from .money import share
from .receipts import _plan, receipt_out

router = APIRouter(prefix="/api")
ENDINGS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "application/pdf": "pdf"}
# The headings that the CSV import on the site knows come first.
HEAD = ["Date", "Vendor", "Total", "Tax", "Currency", "Category", "Payment", "Tags", "Note", "Warranty until", "My share", "Split with", "Items", "File"]


class _Out(io.RawIOBase):
    """Collects what zipfile writes, so it can be sent piece by piece."""

    def __init__(self):
        self.parts = []

    def writable(self):
        return True

    def write(self, b):
        self.parts.append(bytes(b))
        return len(b)

    def take(self) -> bytes:
        data, self.parts = b"".join(self.parts), []
        return data


def _safe(v):
    """A leading ' stops spreadsheets from running text such as =HYPERLINK(...) as a formula."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v


def _file(r: Receipt) -> str:
    shop = re.sub(r"[^\w -]", "", r.vendor).strip()[:60] or "receipt"
    return f"photos/{r.date or 'no date'} {shop} {r.id}.{ENDINGS[r.image_type]}" if r.image_type else ""


def _pieces(user_id: int):
    out = _Out()
    with Session(get_engine()) as db, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        user = db.get(User, user_id)
        shared = shared_ids(user)
        rows = db.scalars(select(Receipt).where(Receipt.user_id.in_(shared), Receipt.deleted_at.is_(None)).order_by(Receipt.date, Receipt.id)).all()
        sheet = io.StringIO()
        w = csv.writer(sheet)
        w.writerow(HEAD)
        for r in rows:
            d = receipt_out(r)
            w.writerow(map(_safe, [
                d["date"], d["vendor"], d["total"], d["tax"], d["currency"], d["category"], d["payment"], ", ".join(d["tags"]), d["note"], d["keep_until"], share(r),
                "; ".join(f"{s['name']} {s['amount']}{' (paid back)' if s['paid'] else ''}" for s in d["splits"]),
                "; ".join(i["name"] + (f" x{i['qty']:g}" if i["qty"] != 1 else "") + (f" {i['amount']}" if i["amount"] is not None else "") for i in d["items"]), _file(r),
            ]))
        z.writestr("receipts.csv", "\ufeff" + sheet.getvalue())  # the mark makes Excel read ₹ correctly
        z.writestr("everything else.json", json.dumps({
            "currency": user.currency, "exchange_rates": user.rate_map, "time_zone": user.timezone, "budgets": {k: v for k, v in _plan(db, user).items() if "limits" in k},
            "bills": [bills._out(b) for b in db.scalars(select(Bill).where(Bill.user_id.in_(shared)))],
            "goals": [goals.goal_out(g) for g in db.scalars(select(Goal).where(Goal.user_id == user.id))],
            "income": [month._income_out(i) for i in db.scalars(select(Income).where(Income.user_id == user.id))],
            "investments": investments.overview(db, user),
            "year_plan": year.year_out(db, user),
        }, ensure_ascii=False, indent=2, default=str))
        yield out.take()
        for r in rows:
            if r.image_type:
                z.writestr(_file(r), r.image, zipfile.ZIP_STORED)  # already compressed
                db.expire(r, ["image"])  # one photo in memory at a time
                yield out.take()
    yield out.take()


@router.get("/backup")
def backup(user: CurrentUser, db: Db):
    """Streamed, because Vercel limits other answers to 4.5 MB."""
    user_id = user.id
    db.close()
    return StreamingResponse(_pieces(user_id), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="budget-buddy-{dt.date.today()}.zip"', "Cache-Control": "no-store"})
