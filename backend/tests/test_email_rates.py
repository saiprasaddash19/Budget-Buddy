"""Exchange rates of the day, the monthly summary and the emails about budgets."""

import datetime as dt
import io
import json
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from test_api import account, outbox  # noqa: F401  (first, because it points the app at a test database)

from fastapi.testclient import TestClient

from app import db, main, rates, reminders, summary
from app.money import money

TODAY = dt.date.today()
LAST = TODAY.replace(day=1) - dt.timedelta(days=1)


class FakeRates:
    """Stands in for frankfurter.dev: answers with what it was given, and notes what was asked."""

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def __call__(self, request, timeout):
        self.asked.append(request.full_url)
        if isinstance(self.answer, Exception):
            raise self.answer
        return io.BytesIO(json.dumps(self.answer).encode())


@pytest.fixture
def ecb(monkeypatch):
    fake = FakeRates({"base": "INR", "rates": {"USD": 0.0125, "EUR": 0.01, "GBP": "x", "JPY": -1, "XXX": 5}})
    monkeypatch.setattr(rates, "urlopen", fake)
    return fake


@pytest.fixture
def mail_on(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")


def user_of(s, email):
    return s.scalar(select(db.User).where(db.User.email == email))


def test_todays_rates(ecb):
    c, _ = account()
    a = c.get("/api/account").json()
    assert [x["symbol"] for x in a["currencies"]][:5] == ["₹", "$", "€", "£", "¥"] and a["rates_on"] is None
    c.put("/api/account", json={"rates": {"Fr": 95}})
    a = c.post("/api/account/rates").json()
    # 1 / 0.0125 = 80; nonsense from the service is left out, and rates typed in are kept.
    assert a["rates"] == {"Fr": 95, "$": 80, "€": 100} and a["rates_on"] == f"{TODAY}"
    assert "from=INR" in ecb.asked[0] and "USD" in ecb.asked[0] and "INR" not in ecb.asked[0].split("to=")[1]
    # A currency the service doesn't know, or no answer at all.
    assert c.put("/api/account", json={"currency": "Fr", "rates": {}}).json()["rates_on"] is None
    assert c.post("/api/account/rates").status_code == 502
    c.put("/api/account", json={"currency": "₹"})
    ecb.answer = OSError("offline")
    assert "could not be reached" in c.post("/api/account/rates").json()["detail"]


def test_rates_every_day(ecb):
    (a, ea), (b, eb) = account(), account()
    assert a.put("/api/account", json={"auto_rates": True}).json()["rates"]["$"] == 80  # fetched straight away
    b.put("/api/account", json={"auto_rates": True})
    ecb.asked.clear()
    with Session(db.get_engine()) as s:
        for e in (ea, eb):
            user_of(s, e).rates_on = None
        s.commit()
        assert rates.refresh_all(s, TODAY) == 2 and len(ecb.asked) == 1  # once for each home currency
        assert rates.refresh_all(s, TODAY) == 0  # already today
    # Changing currency fetches the rates for the new one.
    ecb.answer = {"rates": {"INR": 80.0}}
    assert a.put("/api/account", json={"currency": "USD", "rates": {}}).json()["rates"] == {"₹": 0.0125}


def test_the_summary_of_a_month(outbox, mail_on):
    c, email = account()
    c.put("/api/budget", json={"cat_limits": {"Food": 100}})
    c.post("/api/month/income", json={"name": "Salary", "amount": 1000})
    for day, vendor, total, cat in ((LAST, "Old shop", 200, "Food"), (TODAY, "Bistro <b>\nCall 555", 150, "Food"), (TODAY, "Bus", 50, "Travel")):
        c.post("/api/receipts", json={"date": f"{day}", "vendor": vendor, "total": total, "category": cat, "confidence": 1})
    g = c.post("/api/goals", json={"name": "Recliner sofa", "target": 30}).json()
    c.post(f"/api/goals/{g['id']}/entries", json={"amount": 30, "date": f"{TODAY}"})
    s = c.get("/api/summary").json()
    text = "\n".join(s["lines"])
    assert s["so_far"] and "₹200.00" in s["subject"] and "in 2 receipts" in text
    assert "Food ₹150.00, Travel ₹50.00" in text and "Bistro <b> Call 555, ₹150.00" in text
    assert "Over budget so far: Food by ₹50.00" in text and "Reached: Recliner sofa!" in text and "₹800.00 was left so far" in text
    last = c.get(f"/api/summary?month={LAST:%Y-%m}").json()
    assert not last["so_far"] and "Went over budget: Food by ₹100.00" in "\n".join(last["lines"])
    assert c.get("/api/summary?month=2026-13").status_code == 422
    # Emailed by hand: as text and as HTML, with the receipt's text escaped.
    for _ in range(summary.MANUAL_PER_DAY):
        assert c.post("/api/summary/email").json() == {"sent_to": email}
    assert c.post("/api/summary/email").status_code == 429
    to, subject, body, page = outbox[-1]
    assert to == email and "Bistro" in body and "Bistro &lt;b&gt;" in page and "<b>" not in page.split("<ul")[1].replace("<li", "")


def test_emailing_needs_settings():
    c, _ = account()
    assert c.post("/api/summary/email").status_code == 503
    assert c.get("/api/account").json()["mail_help"] == "local"


def test_budget_emails(outbox, mail_on):
    c, email = account()
    c.put("/api/account", json={"email_budgets": True})
    c.put("/api/budget", json={"cat_limits": {"Food": 100}, "limits": {"Cash": 1000}})
    add = lambda total: c.post("/api/receipts", json={"date": f"{TODAY}", "total": total, "category": "Food", "payment": "Cash", "confidence": 1})  # noqa: E731
    run = lambda: reminders.send_budget_alerts(s, TODAY)  # noqa: E731
    with Session(db.get_engine()) as s:
        add(50)
        assert run() == 0
        add(35)
        assert run() == 1 and outbox[-1][1] == "Your Food budget is at 80%" and "85% used, ₹15.00 left" in outbox[-1][2]
        assert run() == 0  # once for each level
        add(30)
        assert run() == 1 and outbox[-1][1] == "Your Food budget is used up" and "over by ₹15.00" in outbox[-1][2]
        assert run() == 0 and len([m for m in outbox if m[0] == email]) == 2


def test_summary_emails_at_the_start_of_a_month(outbox, mail_on):
    (c, email), (quiet, other) = account(), account()
    for x in (c, quiet):
        x.put("/api/account", json={"email_summary": True})
    c.post("/api/receipts", json={"date": f"{LAST}", "total": 70, "category": "Food", "confidence": 1})
    with Session(db.get_engine()) as s:
        assert reminders.send_summaries(s, TODAY) == 1  # nobody gets an empty one
        assert reminders.send_summaries(s, TODAY) == 0
        assert user_of(s, other).summary_month == f"{LAST:%Y-%m}"
    [m] = [m for m in outbox if m[0] == email]
    assert m[1].startswith(f"Your {LAST:%B %Y} in Budget Buddy") and len(m) == 4


def test_the_daily_job(outbox, mail_on, monkeypatch, ecb):
    c, _ = account()
    c.put("/api/account", json={"email_budgets": True, "email_summary": True})
    monkeypatch.setenv("CRON_SECRET", "s3cret")
    out = c.get("/api/cron/reminders", headers={"Authorization": "Bearer s3cret"}).json()
    assert set(out) == {"sent", "rates", "bills", "budgets", "summaries", "weekly"}


def test_signing_up_with_a_currency():
    c = TestClient(main.app)
    assert c.post("/api/signup", json={"email": f"{uuid.uuid4().hex}@example.com", "password": "secret1", "currency": "¥"}).status_code == 201
    assert c.get("/api/account").json()["currency"] == "¥"
    assert TestClient(main.app).post("/api/signup", json={"email": f"{uuid.uuid4().hex}@example.com", "password": "secret1", "currency": "<b>"}).status_code == 422


@pytest.mark.parametrize("cur, v, text", [
    ("₹", 12345678.5, "₹1,23,45,678.50"), ("₹", 100000, "₹1,00,000.00"), ("₹", 999, "₹999.00"), ("₹", -150000, "₹-1,50,000.00"),
    ("$", 1234.5, "$1,234.50"), ("€", 1000000, "€1,000,000.00"), ("¥", 1500.4, "¥1,500"), ("A$", 12, "A$12.00"),
])
def test_amounts_are_written_as_in_their_currency(cur, v, text):
    assert money(cur, v) == text
