"""Adding up amounts in the user's own currency."""

import json
from collections import defaultdict

from .db import Receipt, User


def money(currency: str, v) -> str:
    return "no amount" if v is None else f"{currency}{float(v):,.2f}"


def share(r: Receipt) -> float | None:
    """What a receipt cost the user: the total without what others owe, paid back or not."""
    others = sum(s["amount"] for s in json.loads(r.splits)) if r.splits else 0
    return None if r.total is None else round(float(r.total) - others, 2)


class Totals:
    """Adds up amounts in the user's currency, keeping apart those with no exchange rate."""

    def __init__(self, user: User):
        self.home, self.rates = user.currency, json.loads(user.rates) if user.rates else {}
        self.total, self.other, self.count = 0.0, defaultdict(float), 0

    def add(self, currency: str, v) -> None:
        self.count += 1
        rate = 1 if currency == self.home else self.rates.get(currency)
        if rate:
            self.total += float(v or 0) * rate
        else:
            self.other[currency] += float(v or 0)

    def left_out(self) -> dict:
        return {c: round(v, 2) for c, v in self.other.items()}

    def out(self) -> dict:
        d = {"receipts": self.count, "total": round(self.total, 2), "currency": self.home}
        if self.other:
            d["not_included_no_exchange_rate"] = self.left_out()
        return d
