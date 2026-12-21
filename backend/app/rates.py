"""Currencies the site knows by name, and today's exchange rates from the European Central Bank.

The rates come from frankfurter.dev, which needs no key. Only currency codes are sent to it,
never anything about the user. What comes back is checked before it is saved.
"""

import datetime as dt
import json
import logging
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .db import Receipt, User, shared_ids

# symbol: (code, name). The symbol is what receipts and the user's own currency are stored as.
KNOWN = {
    "₹": ("INR", "Indian rupee"), "$": ("USD", "US dollar"), "€": ("EUR", "Euro"), "£": ("GBP", "British pound"),
    "¥": ("JPY", "Japanese yen"), "A$": ("AUD", "Australian dollar"), "C$": ("CAD", "Canadian dollar"), "S$": ("SGD", "Singapore dollar"),
}
SOURCE = "https://api.frankfurter.dev/v1/latest"
log = logging.getLogger("uvicorn.error")


class Unavailable(Exception):
    """No rates today; the message says why, for the user."""


def known() -> list[dict]:
    return [{"symbol": s, "code": c, "name": n} for s, (c, n) in KNOWN.items()]


def fetch(home: str, others) -> dict[str, float]:
    """What one unit of each other known currency is worth in the home one."""
    if home not in KNOWN:
        raise Unavailable(f"Today's rates are only available when your own currency is one of {' '.join(KNOWN)}. Type the rates in instead.")
    want = {KNOWN[o][0]: o for o in others if o in KNOWN and o != home}
    if not want:
        return {}
    url = f"{SOURCE}?{urlencode({'from': KNOWN[home][0], 'to': ','.join(sorted(want))})}"
    try:
        with urlopen(Request(url, headers={"User-Agent": "BudgetBuddy/1.0", "Accept": "application/json"}), timeout=8) as r:
            data = json.loads(r.read(100_000))
    except (OSError, ValueError) as e:
        log.warning("Exchange rates not available: %s", e)
        raise Unavailable("The exchange rate service could not be reached. Try again later, or type the rates in.")
    found = data.get("rates") if isinstance(data, dict) else None
    out = {}
    for code, v in (found if isinstance(found, dict) else {}).items():
        if code in want and isinstance(v, (int, float)) and not isinstance(v, bool) and 1e-6 <= v <= 1e6:
            out[want[code]] = float(f"{1 / v:.6g}")
    if not out:
        raise Unavailable("The exchange rate service sent nothing usable. Try again later, or type the rates in.")
    return out


def update(db: Session, user: User, today: dt.date | None = None, fetched: dict[str, float] | None = None) -> None:
    """Save today's rates for every known currency. Rates typed in for other currencies are kept."""
    new = fetch(user.currency, KNOWN) if fetched is None else fetched
    user.set_rates({**user.rate_map, **new})
    user.rates_on = f"{today or dt.date.today()}"


def on_receipts(db: Session, user: User) -> set[str]:
    return set(db.scalars(select(Receipt.currency).where(Receipt.user_id.in_(shared_ids(user)), Receipt.deleted_at.is_(None)).distinct()))


def refresh_all(db: Session, today: dt.date) -> int:
    """For everyone who asked for it: today's rates, fetched once for each home currency. Returns how many were updated."""
    fetched: dict[str, dict | None] = {}
    done = 0
    for u in db.scalars(select(User).where(User.auto_rates, or_(User.rates_on.is_(None), User.rates_on != f"{today}"))):
        if u.currency not in fetched:
            try:
                fetched[u.currency] = fetch(u.currency, KNOWN)
            except Unavailable:
                fetched[u.currency] = None
        if fetched[u.currency]:
            update(db, u, today, fetched[u.currency])
            done += 1
    db.commit()
    return done
