"""PDF reports, the daily coin and recovery codes."""

import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from test_api import account, outbox  # noqa: F401  (first, because it points the app at a test database)

from app import auth, coins, db, main, report

D = dt.date


def user_of(s, email):
    return s.scalar(select(db.User).where(db.User.email == email))


@pytest.fixture
def written(monkeypatch):
    """Every text put on the page, because the PDF itself holds glyph numbers."""
    from fpdf import FPDF

    said, cell, multi = [], FPDF.cell, FPDF.multi_cell

    def note(real):
        def f(self, w, h=None, text="", *a, **k):
            said.append(text)
            return real(self, w, h, text, *a, **k)
        return f

    monkeypatch.setattr(FPDF, "cell", note(cell))
    monkeypatch.setattr(FPDF, "multi_cell", note(multi))
    return said


def fill(c):
    c.post("/api/month/income", json={"name": "Salary", "amount": 50000})
    c.put("/api/budget", json={"cat_limits": {"Food": 1000}})
    for day, vendor, total, cat, more in (
            ("2026-01-05", "Bistro", 900, "Food", {}), ("2026-03-02", "Air Nowhere", 24000, "Travel", {}), ("2026-03-09", "Bistro", 1500, "Food", {}),
            ("2026-03-09", "BISTRO", 600, "Food", {"splits": [{"name": "Asha", "amount": 100}], "items": [{"name": "Thali", "qty": 1, "amount": 600}]}),
            ("2026-03-10", "नमस्ते 🍕\n\x07 <b>", 50, "Food", {"tax": 5}), ("2026-03-11", "Abroad", 7, "Shopping", {"currency": "$"}), ("2025-06-01", "Old", 100, "Food", {})):
        assert c.post("/api/receipts", json={"date": day, "vendor": vendor, "total": total, "category": cat, "confidence": 1, **more}).status_code == 201


def test_month_report(written):
    c, email = account()
    fill(c)
    r = c.get("/api/report/month?month=2026-03")
    assert r.content.startswith(b"%PDF") and r.headers["content-type"] == "application/pdf" and "budget-buddy-2026-03.pdf" in r.headers["content-disposition"]
    text = "\n".join(map(str, written))
    assert "₹26,050.00" in text  # 24000 + 1500 + 500 of the split one + 50
    assert "Not counted, as there is no exchange rate: $7.00." in text and "Thali" in text
    assert "₹2,000.00" in text  # both spellings of Bistro together
    assert "?????? ? <b>" in text and "Most on 2 Mar: ₹24,000.00." in text and "205%" in text


def test_year_report(written):
    c, email = account()
    fill(c)
    with Session(db.get_engine()) as s:
        data = report.year_pdf(s, user_of(s, email), 2026, D(2027, 1, 1))
    assert data.startswith(b"%PDF")
    text = "\n".join(map(str, written))
    assert "Most spent: March, ₹26,050.00, mainly on Travel (₹24,000.00)." in text and "Least spent: January, ₹900.00." in text
    assert "₹26,950.00" in text and "₹100.00" in text and "₹6,00,000.00" in text  # the year, the year before, and twelve salaries
    assert c.get("/api/report/year?year=2026").headers["content-type"] == "application/pdf"


def test_reports_without_receipts_or_rights():
    c, _ = account()
    assert c.get("/api/report/month?month=2024-02").content.startswith(b"%PDF") and c.get("/api/report/year?year=2024").content.startswith(b"%PDF")
    assert [c.get("/api/report/" + x).status_code for x in ("month?month=2026-13", "month?month=0000-01", "year?year=1", "year?year=x", "year")] == [422] * 5
    assert TestClient(main.app).get("/api/report/year?year=2026").status_code == 401


def test_a_long_month():
    c, email = account()
    rows = [{"date": "2026-05-05", "vendor": "Shop " + "W" * 150, "total": 1, "confidence": 1} for _ in range(300)]
    assert c.post("/api/receipts/import", json={"receipts": rows}).status_code < 300
    assert c.get("/api/report/month?month=2026-05").content.count(b"/Type /Page\n") > 5


def test_daily_coins(monkeypatch):
    c, _ = account()
    day = [D(2026, 12, 1)]
    monkeypatch.setattr(coins, "today_for", lambda _: day[0])
    first = c.get("/api/coins").json()
    assert (first["coins"], first["collected"], first["today"], first["step"]) == (0, False, 5, 0)
    got = []
    for _ in range(8):
        got.append(c.post("/api/coins").json()["got"])
        assert c.post("/api/coins").status_code == 409
        day[0] += dt.timedelta(days=1)
    assert got == [*coins.WEEK, coins.WEEK[0]]  # the week starts over, the run goes on
    assert c.get("/api/coins").json()["run"] == 8
    day[0] += dt.timedelta(days=1)
    assert c.get("/api/coins").json()["run"] == 0  # a day was missed
    assert c.post("/api/coins").json()["run"] == 1
    day[0] -= dt.timedelta(days=1)
    assert c.post("/api/coins").status_code == 409  # setting the clock back doesn't pay


def test_buying_a_look():
    c, email = account()
    assert c.put("/api/coins/look", json={"look": "forest"}).status_code == 409
    with Session(db.get_engine()) as s:
        user_of(s, email).coins = 60
        s.commit()
    d = c.put("/api/coins/look", json={"look": "forest"}).json()
    assert d["coins"] == 10 and d["look"] == "forest" and [x["name"] for x in d["looks"] if x["owned"]] == ["forest"]
    assert c.put("/api/coins/look", json={"look": ""}).json()["look"] == ""
    assert c.put("/api/coins/look", json={"look": "forest"}).json()["coins"] == 10  # paid for once
    assert c.put("/api/coins/look", json={"look": "gold"}).status_code == 422


def test_recovery_code():
    c, email = account()
    assert not c.get("/api/account").json()["has_recovery"]
    assert c.post("/api/account/recovery", json={"password": "wrong-one"}).status_code == 403
    old = c.post("/api/account/recovery", json={"password": "secret1"}).json()["code"]
    code = c.post("/api/account/recovery", json={"password": "secret1"}).json()["code"]
    assert len(code) == 23 and c.get("/api/account").json()["has_recovery"]
    x = TestClient(main.app)
    use = lambda e, k: x.post("/api/recover", json={"email": e, "code": k, "password": "changed1"}).status_code  # noqa: E731
    assert (use(email, old), use("no" + email, code), use(email, "")) == (400, 400, 400)
    assert use(email.upper(), code.lower().replace("-", " ")) == 204
    assert use(email, code) == 400  # once
    assert c.get("/api/me").status_code == 401 and x.post("/api/login", json={"email": email, "password": "changed1"}).status_code == 200


def test_recovery_codes_cannot_be_guessed_at_leisure():
    c, email = account()
    code = c.post("/api/account/recovery", json={"password": "secret1"}).json()["code"]
    for _ in range(auth.PAIR_LIMIT):
        c.post("/api/recover", json={"email": email, "code": "x", "password": "changed1"})
    assert c.post("/api/recover", json={"email": email, "code": code, "password": "changed1"}).status_code == 429
