"""Confirming and changing email addresses, the weekly email, no-spend days and the bills calendar."""

import datetime as dt
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from test_api import account, outbox  # noqa: F401  (first, because it points the app at a test database)

from app import auth, bills, db, main, month, reminders

D = dt.date


@pytest.fixture
def mail_on(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")


def token(message):
    return re.search(r"#verify=(\S+)", message[2])[1]


def new():
    return f"{uuid.uuid4().hex}@example.com"


def user_of(s, email):
    return s.scalar(select(db.User).where(db.User.email == email))


def test_confirming_an_address(outbox, mail_on):
    c, email = TestClient(main.app), new()
    c.post("/api/signup", json={"email": email, "password": "secret1"})
    [m] = outbox
    assert m[0] == email and not c.get("/api/account").json()["email_verified"]
    assert c.post("/api/summary/email").status_code == 403
    c.put("/api/account", json={"email_reminders": True})
    c.post("/api/bills", json={"name": "Rent", "due_day": 1})
    with Session(db.get_engine()) as s:
        reminders.send_due(s, D(2027, 3, 1))
        assert len(outbox) == 1  # nothing goes to an address nobody confirmed
        elsewhere = TestClient(main.app)
        assert elsewhere.post("/api/verify", json={"token": "x" + token(m)}).status_code == 400
        assert elsewhere.post("/api/reset", json={"token": token(m), "password": "changed1"}).status_code == 400  # not a reset link
        assert elsewhere.post("/api/verify", json={"token": token(m)}).json() == {"email": email, "changed": False}
        assert elsewhere.post("/api/verify", json={"token": token(m)}).status_code == 400
        assert c.get("/api/account").json()["email_verified"] and c.post("/api/account/confirm").status_code == 409
        reminders.send_due(s, D(2027, 3, 1))
        assert outbox[-1][1] == "Rent is due today" and "<li" in outbox[-1][3]


def test_asking_for_the_link_again(outbox, mail_on, monkeypatch):
    c, email = account(confirmed=False)
    for _ in range(auth.CONFIRM_LIMIT):
        assert c.post("/api/account/confirm").json() == {"sent_to": email}
    assert c.post("/api/account/confirm").status_code == 429 and len(outbox) == auth.CONFIRM_LIMIT
    with Session(db.get_engine()) as s:
        for link in s.scalars(select(db.EmailLink)):
            link.expires_at = db.utcnow() - dt.timedelta(minutes=1)
        s.commit()
    assert c.post("/api/verify", json={"token": token(outbox[-1])}).status_code == 400
    monkeypatch.setenv("SMTP_HOST", "")
    assert c.post("/api/account/confirm").status_code == 503


def test_changing_the_address(outbox, mail_on):
    (c, old), (_, taken) = account(), account()
    typo, address = new(), new()
    ask = lambda e, p="secret1": c.post("/api/account/email", json={"email": e, "password": p}).status_code  # noqa: E731
    assert (ask(address, "wrong-one"), ask(taken), ask(old)) == (403, 409, 409) and not outbox
    assert ask(typo) == 202 and ask(address) == 202
    first, second = map(token, outbox)
    c.post("/api/forgot", json={"email": old})
    reset = re.search(r"#reset=(\S+)", outbox[-1][2])[1]
    assert c.post("/api/verify", json={"token": first}).status_code == 400  # replaced by the second one
    # Whoever gets the link can't take the account over with it: it needs the owner's session.
    for stranger in (TestClient(main.app), account()[0]):
        assert stranger.post("/api/verify", json={"token": second}).status_code == 403
    assert c.get("/api/account").json()["email"] == old
    assert c.post("/api/verify", json={"token": second}).json() == {"email": address, "changed": True}
    assert outbox[-1][0] == old and address in outbox[-1][2]
    assert c.post("/api/reset", json={"token": reset, "password": "changed1"}).status_code == 400
    assert c.post("/api/login", json={"email": address, "password": "secret1"}).status_code == 200
    assert c.post("/api/login", json={"email": old, "password": "secret1"}).status_code == 401


def test_address_taken_meanwhile(outbox, mail_on):
    (c, old), address = account(), new()
    c.post("/api/account/email", json={"email": address, "password": "secret1"})
    account(address)
    assert c.post("/api/verify", json={"token": token(outbox[0])}).status_code == 409
    assert c.get("/api/account").json()["email"] == old


def test_links_on_vercel_are_sent_before_answering(outbox, mail_on, monkeypatch):
    monkeypatch.setattr(auth, "ON_VERCEL", True)
    monkeypatch.setattr(auth.BackgroundTasks, "add_task", lambda *_: pytest.fail("sent too late"))
    c, email = TestClient(main.app, base_url="https://testserver"), new()
    assert c.post("/api/signup", json={"email": email, "password": "secret1"}).json()["email"] == email
    assert c.post("/api/account/confirm").json() == {"sent_to": email} and len(outbox) == 2
    c.post("/api/account/email", json={"email": "n" + email, "password": "secret1"})
    assert c.post("/api/verify", json={"token": token(outbox[-1])}).json()["changed"] and outbox[-1][0] == email


def test_weekly_email(outbox, mail_on):
    (c, email), (quiet, other) = account(), account()
    for x in (c, quiet):
        assert x.put("/api/account", json={"email_weekly": True}).json()["email_weekly"]
    for day, total in ((D(2027, 1, 20), 100), (D(2027, 1, 25), 150), (D(2027, 1, 31), 50), (D(2027, 2, 1), 999)):
        c.post("/api/receipts", json={"date": f"{day}", "vendor": "Shop", "total": total, "category": "Food", "confidence": 1})
    c.post("/api/bills", json={"name": "Rent", "amount": 900, "due_day": 5})
    c.post("/api/bills", json={"name": "Later", "due_day": 20})
    with Session(db.get_engine()) as s:
        run = lambda day: reminders.send_weekly(s, day)  # noqa: E731
        assert run(dt.date.today()) == 0  # starts next Monday
        assert (run(D(2027, 2, 2)), run(D(2027, 2, 3))) == (1, 0)  # Monday's was missed, so a day later, once
        assert user_of(s, other).week_mail == "2027-02-01"  # nothing to say
    [m] = outbox
    assert m[0] == email and m[1] == "Your week: ₹200.00 spent" and len(m) == 4
    assert "₹100.00 more than the week before" in m[2] and "Rent on Friday (₹900.00)" in m[2] and "Later" not in m[2]


def test_no_spend_days():
    c, email = account()
    add = lambda day, **k: c.post("/api/receipts", json={"date": f"2027-01-{day:02d}", "vendor": "Shop", "total": 5, "confidence": 1, **k})  # noqa: E731

    def on(day):
        with Session(db.get_engine()) as s:
            return month.plan(s, user_of(s, email), D(2027, 1, day))["no_spend_days"]

    assert on(10)["streak"] == on(10)["best"] == 0 and {x["kind"] for x in on(10)["days"]} == {"unknown"}
    add(1), add(6)
    assert (on(10)["streak"], on(10)["best"], on(10)["this_month"]) == (3, 4, 7)
    add(8, vendor="City Rent")
    assert on(10)["streak"] == 1
    c.post("/api/bills", json={"name": "City Rent", "due_day": 8})
    add(9, splits=[{"name": "Asha", "amount": 5}])
    assert on(10)["streak"] == 3  # neither a bill nor what others owe is the user's choice to spend
    add(10)
    d = on(10)
    assert d["streak"] == 0 and d["spent_today"] and len(d["days"]) == 28
    assert {b["name"] for b in d["badges"] if b["earned"]} == {"First receipt", "Three quiet days"}
    assert c.put("/api/streaks/target", json={"days": 8}).json() == {"target": 8} and on(10)["target"] == 8
    assert c.put("/api/streaks/target", json={"days": 32}).status_code == 422
    assert c.put("/api/streaks/target", json={}).json() == {"target": None}


def test_bills_calendar():
    c, _ = account()
    c.post("/api/bills", json={"name": "Rent; flat 2, " + "é" * 60, "amount": 100000, "due_day": 31})
    c.post("/api/bills", json={"name": "Phone\nBEGIN:VEVENT", "due_day": 5})
    r = c.get("/api/bills/calendar.ics")
    assert r.headers["content-type"].startswith("text/calendar") and "bills.ics" in r.headers["content-disposition"]
    assert all(len(x.encode()) <= 75 for x in r.text.split("\r\n"))
    text = r.text.replace("\r\n ", "")
    assert "BYMONTHDAY=28,29,30,31;BYSETPOS=-1" in text and "RRULE:FREQ=MONTHLY;BYMONTHDAY=5\r\n" in text
    assert "SUMMARY:Rent\\; flat 2\\, é" in text and "₹1\\,00\\,000.00" in text
    assert text.split("\r\n").count("BEGIN:VEVENT") == 2  # a name can't add an event of its own
    february = bills.as_calendar([db.Bill(id=1, name="x", due_day=31)], "₹", D(2027, 2, 10))
    assert "DTSTART;VALUE=DATE:20270228" in february
    assert TestClient(main.app).get("/api/bills/calendar.ics").status_code == 401


def test_old_accounts_count_as_confirmed():
    assert str(db.User.__table__.c.email_verified.server_default.arg) == "true"
