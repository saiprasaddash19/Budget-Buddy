"""API tests. SQLite by default; set TEST_DATABASE_URL to run them against Postgres."""

import base64
import csv
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
import zipfile
from pathlib import Path
from unittest import mock

_sqlite = (Path(tempfile.mkdtemp()) / "test.db").as_posix()
# Set before importing the app, so backend/.env can never point the tests at real data.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{_sqlite}"
os.environ["GEMINI_API_KEY"] = "test"  # nor at the real Gemini
os.environ.update(dict.fromkeys(("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM"), ""))  # nor at real email

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, delete, event, inspect, select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app import auth, db, mail, main, month, reminders  # noqa: E402
from app.extract import clean  # noqa: E402
from scripts import setup_db, setup_mail  # noqa: E402

PHOTO = b"\xff\xd8" + bytes(200_000)
BILL = {"date": "2026-12-09", "vendor": "Café ☕", "total": 1533.0, "tax": 73.01, "currency": "₹",
        "category": "Food", "payment": "UPI", "confidence": 0.9, "reviewed": False,
        "note": "Team lunch", "tags": ["office", "Claim back"],
        "items": [{"name": "Thali", "qty": 3.0, "amount": 1460.0}]}
READ = {k: v for k, v in BILL.items() if k not in ("reviewed", "note", "tags")} | {"unsure": []}  # what extraction returns

REAL_SEND = mail.send


@pytest.fixture(autouse=True)
def outbox(monkeypatch):
    """Collect emails instead of sending them, and start each test without recorded attempts."""
    sent = []
    monkeypatch.setattr(mail, "send", lambda *message: sent.append(message))
    with Session(db.get_engine()) as s:
        s.execute(delete(db.Attempt))
        s.execute(delete(db.RateLimit))
        s.commit()
    return sent


def account(email=None, confirmed=True):
    c = TestClient(main.app)
    email = email or f"{uuid.uuid4().hex}@example.com"
    with mock.patch.object(auth, "send_link"):  # test_verify.py tests that email
        r = c.post("/api/signup", json={"email": email, "password": "secret1", "name": "Test"})
    assert r.status_code == 201
    if confirmed:
        with Session(db.get_engine()) as s:
            s.scalar(select(db.User).where(db.User.email == email)).email_verified = True
            s.commit()
    return c, email


def test_signup_login_logout():
    c, email = account()
    assert c.get("/api/me").json() == {"email": email, "name": "Test"}
    assert c.post("/api/signup", json={"email": email.upper(), "password": "secret1"}).status_code == 409
    assert c.post("/api/login", json={"email": email, "password": "wrong-one"}).status_code == 401
    old = c.cookies["rd_session"]
    assert c.post("/api/logout").status_code == 204
    assert c.get("/api/me").status_code == 401
    assert TestClient(main.app, cookies={"rd_session": old}).get("/api/me").status_code == 401
    assert c.post("/api/login", json={"email": email, "password": "secret1"}).status_code == 200
    assert c.get("/api/me").status_code == 200


def test_receipt_round_trip():
    c, _ = account()
    url = "data:image/jpeg;base64," + base64.b64encode(PHOTO).decode()
    made = c.post("/api/receipts", json={**BILL, "image": url})
    assert made.status_code == 201
    r = made.json()
    assert {k: r[k] for k in BILL} == BILL
    img = c.get(r["image"])
    assert img.content == PHOTO and img.headers["content-type"] == "image/jpeg"

    changed = c.put(f"/api/receipts/{r['id']}", json={**BILL, "total": None, "reviewed": True}).json()
    assert changed["total"] is None and changed["reviewed"] and changed["image"]
    assert c.get("/api/receipts").json() == [changed]
    assert c.delete(f"/api/receipts/{r['id']}").status_code == 204
    assert c.get("/api/receipts").json() == []


def test_receipts_are_private():
    (a, _), (b, _) = account(), account()
    rid = a.post("/api/receipts", json=BILL).json()["id"]
    assert b.get("/api/receipts").json() == []
    assert b.get(f"/api/receipts/{rid}/image").status_code == 404
    assert b.put(f"/api/receipts/{rid}", json=BILL).status_code == 404
    assert b.delete(f"/api/receipts/{rid}").status_code == 404
    assert TestClient(main.app).get("/api/receipts").status_code == 401


@pytest.mark.parametrize("bad", [
    {"category": "Nope"}, {"payment": "Nope"}, {"total": 1e12}, {"date": "2026-02-31"}, {"vendor": "x" * 201},
    {"tags": ["a,b"]}, {"tags": ["x" * 31]}, {"tags": [str(n) for n in range(11)]}, {"note": "x" * 1001},
])
def test_bad_receipts_are_rejected(bad):
    assert account()[0].post("/api/receipts", json={**BILL, **bad}).status_code == 422


def test_only_images_can_be_stored():
    c, _ = account()
    assert c.post("/api/receipts", json={**BILL, "image": "data:text/html;base64,PGI+"}).status_code == 415


def test_budget_round_trip():
    c, _ = account()
    assert c.get("/api/budget").json() == {"limits": {}, "alerted": {}, "cat_limits": {}, "cat_alerted": {}, "when": "new", "last": "", "carried": {"payment": {}, "category": {}}}
    plan = {"limits": {"UPI": 3000.0, "Card": 99.5}, "alerted": {"UPI": {"m": "2026-12", "l": 80}},
            "cat_limits": {"Food": 10.0, "Other": 5.0}, "cat_alerted": {"Other": {"m": "2026-12", "l": 100}}, "when": "30", "last": "x"}
    for _ in range(2):  # saving the same plan twice must not clash with itself
        assert c.put("/api/budget", json=plan).json() == {**plan, "carried": {"payment": {}, "category": {}}}
    assert c.get("/api/budget").json() == {**plan, "carried": {"payment": {}, "category": {}}}
    assert c.put("/api/budget", json={"limits": {"Nope": 5}}).status_code == 422
    assert c.put("/api/budget", json={"cat_limits": {"Nope": 5}}).status_code == 422


def test_bills():
    (c, _), (other, _) = account(), account()
    new = {"name": " Power Co ", "amount": None, "category": "Electricity", "payment": "UPI", "due_day": 31}
    b = c.post("/api/bills", json=new).json()
    assert b == {**new, "name": "Power Co", "id": b["id"], "paid_month": None, "receipt_id": None}
    path = f"/api/bills/{b['id']}"
    assert c.put(path, json={**new, "amount": 950.5}).json()["amount"] == 950.5

    pay = {"month": "2026-12", "receipt": BILL}
    assert other.post(path + "/pay", json=pay).status_code == 404
    assert other.put(path, json=new).status_code == other.delete(path).status_code == 404
    assert other.get("/api/receipts").json() == other.get("/api/bills").json() == []

    done = c.post(path + "/pay", json=pay).json()
    assert done["bill"]["paid_month"] == "2026-12" and done["receipt"]["total"] == BILL["total"]
    assert c.post(path + "/pay", json=pay).status_code == 409
    assert len(c.get("/api/receipts").json()) == 1
    # Deleting the receipt makes the bill unpaid again; deleting the bill keeps its receipts.
    c.delete(f"/api/receipts/{done['receipt']['id']}")
    assert c.get("/api/bills").json()[0]["paid_month"] is None
    assert c.post(path + "/pay", json={**pay, "month": "2027-01"}).status_code == 201
    assert c.delete(path).status_code == 204
    assert c.get("/api/bills").json() == [] and len(c.get("/api/receipts").json()) == 1


@pytest.mark.parametrize("bad", [{"name": "  "}, {"due_day": 0}, {"due_day": 32}, {"amount": -5}, {"category": "Nope"}])
def test_bad_bills_are_rejected(bad):
    assert account()[0].post("/api/bills", json={"name": "X", "due_day": 5, **bad}).status_code == 422


def test_extract(monkeypatch):
    monkeypatch.setattr(main, "extract_receipt", lambda data, kind: clean({"vendor": "Shop", "total": 5}))
    files = {"file": ("a.jpg", b"x", "image/jpeg")}
    assert TestClient(main.app).post("/api/extract", files=files).status_code == 401
    c, _ = account()
    assert c.post("/api/extract", files=files).json()["vendor"] == "Shop"
    assert c.post("/api/extract", files={"file": ("a.txt", b"x", "text/plain")}).status_code == 415


def test_clean():
    assert clean(READ) == READ
    assert clean({"date": "2026-02-31", "vendor": 7, "total": float("nan"), "tax": True, "currency": None,
                  "category": "Nope", "payment": None, "confidence": 9}) == {
        "date": None, "vendor": None, "total": None, "tax": None, "currency": "",
        "category": "Other", "payment": "", "items": [], "unsure": [], "confidence": 1.0}
    assert clean({"confidence": "high", "total": 1e12})["confidence"] == 0.5
    assert clean({"currency": "†"})["currency"] == "" and clean({"currency": "Rs."})["currency"] == "₹"
    assert clean({"date": (dt.date.today() + dt.timedelta(days=20)).isoformat()})["unsure"] == ["date"]


def test_tags_are_tidied():
    c, _ = account()
    r = c.post("/api/receipts", json={**BILL, "tags": [" Office ", "office", "", "gift"]}).json()
    assert r["tags"] == ["office", "gift"]


def test_pdf(monkeypatch):
    c, _ = account()
    pdf = b"%PDF-1.4 test"
    url = "data:application/pdf;base64,"
    r = c.post("/api/receipts", json={**BILL, "image": url + base64.b64encode(pdf).decode()}).json()
    assert r["pdf"] and c.get(r["image"]).headers["content-type"] == "application/pdf"
    assert c.post("/api/receipts", json={**BILL, "image": url + base64.b64encode(b"<html>").decode()}).status_code == 422


def test_sign_in_limit():
    c, email = account()
    bad = {"email": email, "password": "wrong-one"}
    for _ in range(auth.PAIR_LIMIT):
        assert c.post("/api/login", json=bad).status_code == 401
    good = {"email": email, "password": "secret1"}
    assert c.post("/api/login", json=good).status_code == 429
    _, other = account()
    assert c.post("/api/login", json={**good, "email": other}).status_code == 200


def test_password_reset(outbox):
    c, email = account()
    assert c.post("/api/forgot", json={"email": "nobody-" + email}).status_code == 202 and not outbox
    assert c.post("/api/forgot", json={"email": email}).status_code == 202
    to, _, body = outbox[0]
    token = re.search(r"#reset=(\S+)", body).group(1)
    assert to == email
    assert c.post("/api/reset", json={"token": "x" + token, "password": "changed1"}).status_code == 400
    assert c.post("/api/reset", json={"token": token, "password": "changed1"}).status_code == 204
    assert c.post("/api/reset", json={"token": token, "password": "again123"}).status_code == 400
    assert c.get("/api/me").status_code == 401  # signed out everywhere
    assert c.post("/api/login", json={"email": email, "password": "secret1"}).status_code == 401
    assert c.post("/api/login", json={"email": email, "password": "changed1"}).status_code == 200


def test_reset_lifts_the_sign_in_limit(outbox):
    c, email = account()
    for _ in range(auth.PAIR_LIMIT):
        c.post("/api/login", json={"email": email, "password": "wrong-one"})
    c.post("/api/forgot", json={"email": email})
    token = re.search(r"#reset=(\S+)", outbox[0][2]).group(1)
    c.post("/api/reset", json={"token": token, "password": "changed1"})
    assert c.post("/api/login", json={"email": email, "password": "changed1"}).status_code == 200
    for _ in range(5):
        c.post("/api/forgot", json={"email": email})
    assert len(outbox) == auth.RESET_EMAIL_LIMIT


def test_expired_reset_link(outbox):
    c, email = account()
    c.post("/api/forgot", json={"email": email})
    with Session(db.get_engine()) as s:
        for row in s.scalars(select(db.PasswordReset)):
            row.expires_at = db.utcnow()
        s.commit()
    token = re.search(r"#reset=(\S+)", outbox[0][2]).group(1)
    assert c.post("/api/reset", json={"token": token, "password": "changed1"}).status_code == 400


def test_household():
    (a, _), (b, _), (x, _) = account(), account(), account()
    rid = a.post("/api/receipts", json=BILL).json()["id"]
    b.post("/api/receipts", json=BILL)
    bill = a.post("/api/bills", json={"name": "Rent", "due_day": 1}).json()["id"]
    a.put("/api/budget", json={"limits": {"UPI": 5}})
    code = a.post("/api/household/invite").json()["code"]
    assert a.post("/api/household/join", json={"code": code}).status_code == 409
    assert b.post("/api/household/join", json={"code": "wrong"}).status_code == 404
    joined = b.post("/api/household/join", json={"code": f" {code} "}).json()
    assert [m["owner"] for m in joined["members"]] == [True, False]

    assert len(a.get("/api/receipts").json()) == len(b.get("/api/receipts").json()) == 2
    assert b.put(f"/api/receipts/{rid}", json={**BILL, "vendor": "Edited"}).json()["vendor"] == "Edited"
    assert b.post(f"/api/bills/{bill}/pay", json={"month": "2026-12", "receipt": BILL}).status_code == 201
    assert b.get("/api/budget").json()["limits"] == {}  # budgets stay personal
    assert x.get("/api/receipts").json() == [] and x.get(f"/api/receipts/{rid}/image").status_code == 404

    assert b.post("/api/household/invite").status_code == 403
    me, other = (m["id"] for m in joined["members"])
    assert b.delete(f"/api/household/members/{me}").status_code == 403
    assert len(a.delete(f"/api/household/members/{other}").json()["members"]) == 1
    assert b.get(f"/api/receipts/{rid}/image").status_code == 404
    assert b.put(f"/api/receipts/{rid}", json=BILL).status_code == 404
    assert len(b.get("/api/receipts").json()) == 2  # own receipt and the payment made for the household
    assert b.post("/api/household/join", json={"code": code}).status_code == 404  # removing someone ends the code


def test_owner_leaving_ends_the_household():
    (a, _), (b, _) = account(), account()
    code = a.post("/api/household/invite").json()["code"]
    b.post("/api/household/join", json={"code": code})
    assert len(a.post("/api/household/leave").json()["members"]) == 1
    assert len(b.get("/api/account").json()["members"]) == 1
    assert b.post("/api/household/join", json={"code": code}).status_code == 404


def test_daily_reminder_job(outbox, monkeypatch):
    c, email = account()
    c.put("/api/account", json={"email_reminders": True})
    c.post("/api/bills", json={"name": "Rent", "amount": 5, "due_day": dt.date.today().day})
    assert c.get("/api/cron/reminders").status_code == 401  # no secret set
    monkeypatch.setenv("CRON_SECRET", "s3cret")
    assert c.get("/api/cron/reminders", headers={"Authorization": "Bearer no"}).status_code == 401
    ok = {"Authorization": "Bearer s3cret"}
    assert c.get("/api/cron/reminders", headers=ok).json() == {"sent": 0, "rates": 0} and not outbox  # email isn't set up
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")
    c.get("/api/cron/reminders", headers=ok)
    assert [m[0] for m in outbox if m[0] == email] == [email]


def test_limits_on_accounts_and_reading(monkeypatch):
    monkeypatch.setattr(auth, "SIGNUP_LIMIT", 1)
    c, _ = account()
    assert c.post("/api/signup", json={"email": "x@example.com", "password": "secret1"}).status_code == 429
    monkeypatch.setattr(main, "READ_LIMIT", 0)
    monkeypatch.setattr(main.gemini, "ready", lambda: True)
    assert c.post("/api/extract", files={"file": ("a.jpg", b"\xff\xd8\xff" + b"0" * 50, "image/jpeg")}).status_code == 429


def test_database_addresses():
    """Addresses as Supabase and Vercel show them."""
    for url in ("postgresql://postgres.abc:p%40ss@aws-0-ap-south-1.pooler.supabase.com:6543/postgres",
                "postgres://postgres.abc:p%40ss@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require&supa=base-pooler.x"):
        u = db.connect(url).url
        assert (u.drivername, u.password, u.port, dict(u.query)) == ("postgresql+psycopg", "p@ss", 6543, {})


def test_moving_to_another_database(tmp_path):
    c, email = account()
    demo, _ = account(setup_db.DEMO)
    for x in (c, demo):
        x.post("/api/receipts", json={"vendor": "Shop", "total": 12.5, "date": "2026-12-01", "confidence": 1, "image": "data:image/jpeg;base64," + base64.b64encode(PHOTO).decode()})
    new = create_engine(f"sqlite:///{(tmp_path / 'new.db').as_posix()}")
    event.listen(new, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    db.prepare(new)
    try:
        setup_db.copy(db.get_engine(), new)
    finally:
        assert demo.post("/api/account/delete", json={"password": "secret1"}).status_code < 300
    with Session(new) as s:
        emails = set(s.scalars(select(db.User.email)))
        assert email in emails and setup_db.DEMO not in emails
        mine = s.scalars(select(db.Receipt).join(db.User, db.User.id == db.Receipt.user_id).where(db.User.email == email)).one()
        assert (mine.vendor, float(mine.total), mine.image) == ("Shop", 12.5, PHOTO)
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=k\nDATABASE_URL=mysql://old\n", encoding="utf-8")
    for _ in range(2):
        setup_db.save_url(env, "postgresql://new")
    assert env.read_text(encoding="utf-8").splitlines() == ["GEMINI_API_KEY=k", "# Before: DATABASE_URL=mysql://old", "DATABASE_URL=postgresql://new"]


def test_vercel_settings():
    """The app loads from the folder and the name that Vercel uses, and both package lists agree."""
    root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    module, name = project["tool"]["vercel"]["entrypoint"].split(":")
    assert module.replace(".", "/") + ".py" in json.loads((root / "vercel.json").read_text(encoding="utf-8"))["functions"]
    out = subprocess.run([sys.executable, "-c", f"import {module} as m; print(m.{name}.title)"], cwd=root, capture_output=True, text=True, env={**os.environ, "VERCEL": "1"})
    assert out.stdout.strip() == "Budget Buddy API", out.stderr
    local = (root / "backend/requirements.txt").read_text(encoding="utf-8").split()
    assert {x for x in local if not x.startswith(("uvicorn", "mcp"))} == set(project["project"]["dependencies"])


def test_email_reminders(outbox):
    c, email = account()
    c.post("/api/bills", json={"name": "Power", "amount": 1200, "due_day": 31})
    mine = lambda: [m for m in outbox if m[0] == email]  # noqa: E731

    def run(day):
        with Session(db.get_engine()) as s:
            reminders.send_due(s, dt.date(2027, 2, day))  # 28 days, so day 31 falls on the 28th

    run(26)
    assert mine() == []  # off until asked for
    assert c.put("/api/account", json={"email_reminders": True}).json()["email_reminders"]
    run(24)
    assert mine() == []
    for day in (25, 26, 28):
        run(day)
    assert len(mine()) == 1 and "Power is due in 3 days" in mine()[0][1] and "1,200.00" in mine()[0][2]

    c.post("/api/bills", json={"name": "Water", "due_day": 5})
    run(26)
    assert len(mine()) == 2 and "Water is overdue by 21 days" in mine()[1][1]


def test_paid_bills_are_not_reminded():
    paid = db.Bill(name="x", due_day=1, paid_month="2027-02", receipt=db.Receipt())
    assert reminders.stage(paid, dt.date(2027, 2, 9)) is None
    assert reminders.stage(paid, dt.date(2027, 3, 9))[0] == "2027-03:late"


def test_old_tables_gain_new_columns(tmp_path):
    e = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    db.Base.metadata.create_all(e)
    with e.begin() as c:
        c.execute(text("ALTER TABLE receipts DROP COLUMN note"))
        c.execute(text("ALTER TABLE users DROP COLUMN household_id"))
    db.add_missing_columns(e)
    db.add_missing_columns(e)
    assert "note" in {x["name"] for x in inspect(e).get_columns("receipts")}
    assert "household_id" in {x["name"] for x in inspect(e).get_columns("users")}


def test_smtp_is_encrypted_before_signing_in(monkeypatch):
    calls = []

    class Server:
        def __init__(self, host, port, timeout):
            calls.append((host, port))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def starttls(self, context):
            calls.append("starttls")

        def login(self, user, password):
            calls.append((user, password))

        def send_message(self, msg, to_addrs):
            calls.append((msg["From"], to_addrs, msg["Subject"], msg.get_content().strip()))

    monkeypatch.setattr(mail.smtplib, "SMTP", Server)
    for k, v in {"SMTP_HOST": "smtp.test", "SMTP_PORT": "587", "SMTP_USER": "me@test", "SMTP_PASSWORD": "pw", "MAIL_FROM": ""}.items():
        monkeypatch.setenv(k, v)
    REAL_SEND("you@test", "Hi", "Rent ₹5")
    assert calls == [("smtp.test", 587), "starttls", ("me@test", "pw"), ("Budget Buddy <me@test>", ["you@test"], "Hi", "Rent ₹5")]

    # Gmail needs no server name, and its app password may be pasted as Google shows it.
    calls.clear()
    for k, v in {"SMTP_HOST": "", "SMTP_PORT": "", "SMTP_USER": "site@gmail.com", "SMTP_PASSWORD": "abcd efgh\u00a0ijkl mnop"}.items():
        monkeypatch.setenv(k, v)
    REAL_SEND("you@test", "Hi", "x")
    assert calls[0] == ("smtp.gmail.com", 587) and calls[2] == ("site@gmail.com", "abcdefghijklmnop")
    monkeypatch.setenv("SMTP_PASSWORD", "")
    assert not mail.configured()


def test_saving_the_mail_settings(tmp_path):
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=k\n# SMTP_USER=you@gmail.com\n# SMTP_PASSWORD=\n", encoding="utf-8")
    for p in ("old", "new"):
        setup_mail.save(env, {"SMTP_USER": "a@gmail.com", "SMTP_PASSWORD": p})
    assert env.read_text(encoding="utf-8").splitlines() == ["GEMINI_API_KEY=k", "SMTP_USER=a@gmail.com", "SMTP_PASSWORD=new"]


def test_reset_email_on_vercel(monkeypatch, outbox):
    c, email = account()
    monkeypatch.setattr(auth, "ON_VERCEL", True)
    monkeypatch.setattr(auth.BackgroundTasks, "add_task", lambda *_: pytest.fail("sent too late"))
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "site.vercel.app")
    assert c.post("/api/forgot", json={"email": email}).status_code == 202
    [(to, _, body)] = outbox
    link = re.search(r"https://site\.vercel\.app/#reset=(\S+)", body)
    assert to == email and c.post("/api/reset", json={"token": link[1], "password": "another1"}).status_code == 204
    assert c.post("/api/login", json={"email": email, "password": "another1"}).status_code == 200


def test_trash_and_restore():
    (a, _), (b, _) = account(), account()
    url = "data:image/jpeg;base64," + base64.b64encode(PHOTO).decode()
    r = a.post("/api/receipts", json={**BILL, "image": url}).json()
    bill = a.post("/api/bills", json={"name": "Rent", "due_day": 1}).json()["id"]
    paid = a.post(f"/api/bills/{bill}/pay", json={"month": "2026-12", "receipt": BILL}).json()["receipt"]["id"]
    ids = [r["id"], paid]
    month = lambda: a.get("/api/bills").json()[0]["paid_month"]  # noqa: E731

    assert a.delete(f"/api/receipts/{r['id']}").status_code == 204
    assert len(a.post("/api/receipts/bulk", json={"ids": ids, "action": "delete"}).json()) == 1  # the other is already there
    assert a.get("/api/receipts").json() == [] and month() is None
    assert a.put(f"/api/receipts/{r['id']}", json=BILL).status_code == 404
    assert [x["days_left"] for x in a.get("/api/receipts/trash").json()] == [30, 30]
    assert a.get(r["image"]).status_code == 200
    assert b.get("/api/receipts/trash").json() == []
    assert b.post("/api/receipts/bulk", json={"ids": ids, "action": "restore"}).json() == []

    assert len(a.post("/api/receipts/bulk", json={"ids": ids, "action": "restore"}).json()) == 2
    assert len(a.get("/api/receipts").json()) == 2 and month() == "2026-12"  # the bill is paid again

    a.post("/api/receipts/bulk", json={"ids": ids, "action": "delete"})
    with Session(db.get_engine()) as s:
        s.get(db.Receipt, r["id"]).deleted_at = db.utcnow() - dt.timedelta(days=31)
        s.commit()
    assert [x["id"] for x in a.get("/api/receipts/trash").json()] == [paid]
    b.delete("/api/receipts/trash")
    assert len(a.get("/api/receipts/trash").json()) == 1
    assert a.delete("/api/receipts/trash").status_code == 204
    assert a.get("/api/receipts/trash").json() == [] and month() is None


def test_bulk_changes():
    (a, _), (b, _) = account(), account()
    ids = [a.post("/api/receipts", json={**BILL, "tags": t}).json()["id"] for t in (["Gift"], [str(n) for n in range(10)])]
    do = lambda who, **kw: who.post("/api/receipts/bulk", json={"ids": ids, **kw})  # noqa: E731
    assert do(b, action="category", value="Rent").json() == []
    assert {x["category"] for x in do(a, action="category", value="Rent").json()} == {"Rent"}
    assert {x["payment"] for x in do(a, action="payment", value="").json()} == {""}
    assert do(a, action="tag", value="gift").status_code == 422  # one is full, so neither changes
    assert a.post("/api/receipts/bulk", json={"ids": ids[:1], "action": "tag", "value": "gift"}).json()[0]["tags"] == ["Gift"]
    assert a.post("/api/receipts/bulk", json={"ids": ids[:1], "action": "tag", "value": "New"}).json()[0]["tags"] == ["Gift", "New"]
    for bad in ({"action": "category", "value": "Nope"}, {"action": "tag", "value": " "}, {"action": "tag", "value": "a,b"}, {"action": "x"}):
        assert do(a, **bad).status_code == 422


def test_import():
    c, _ = account()
    assert c.post("/api/receipts/import", json={"receipts": [BILL, {**BILL, "total": 1e12}]}).status_code == 422
    assert c.get("/api/receipts").json() == []
    assert c.post("/api/receipts/import", json={"receipts": [BILL, {**BILL, "vendor": "Second"}]}).json() == {"added": 2}
    assert len(c.get("/api/receipts").json()) == 2


def test_items_and_currency_are_cleaned():
    d = clean({"currency": "Rs.", "items": [{"name": " Tea ", "qty": 0, "amount": "x"}, {"name": ""}, "x", {"name": "Cup", "qty": 2, "amount": 9}]})
    assert d["currency"] == "₹"
    assert d["items"] == [{"name": "Tea", "qty": 1, "amount": None}, {"name": "Cup", "qty": 2, "amount": 9}]
    assert clean({"items": "none"})["items"] == []


def test_goals():
    a, _ = account()
    b, _ = account()
    today = dt.date.today()
    due = (today.replace(day=1) + dt.timedelta(days=95)).isoformat()  # three months on, so four to save in
    g = a.post("/api/goals", json={"name": "Trip", "target": 1000, "due": due}).json()
    assert g["saved"] == 0 and g["monthly"] == 250
    g = a.post(f"/api/goals/{g['id']}/entries", json={"amount": 300}).json()
    assert g["saved"] == g["this_month"] == 300 and g["monthly"] == 250  # this month's share doesn't shrink as it is paid
    g = a.post(f"/api/goals/{g['id']}/entries", json={"amount": -100, "date": "2020-01-01"}).json()
    assert g["saved"] == 200 and g["this_month"] == 300
    assert a.delete(f"/api/goals/{g['id']}/entries/{g['entries'][-1]['id']}").json()["saved"] == 300
    assert a.put(f"/api/goals/{g['id']}", json={"name": "Trip", "target": 300}).json()["monthly"] is None
    assert a.post(f"/api/goals/{g['id']}/entries", json={"amount": 0}).status_code == 422
    assert b.get("/api/goals").json() == [] and b.delete(f"/api/goals/{g['id']}").status_code == 404
    assert a.delete(f"/api/goals/{g['id']}").status_code == 204 and a.get("/api/goals").json() == []


def test_account_settings():
    c, email = account()
    d = c.put("/api/account", json={"name": " New ", "currency": "USD", "rates": {"INR": 0.012}}).json()
    assert (d["name"], d["currency"], d["rates"], d["email_reminders"]) == ("New", "$", {"₹": 0.012}, False)
    assert c.put("/api/account", json={"email_reminders": True}).json()["currency"] == "$"
    for bad in ({"name": " "}, {"rates": {"$": 0}}, {"currency": ""}):
        assert c.put("/api/account", json=bad).status_code == 422


def test_changing_the_password():
    c, email = account()
    other = TestClient(main.app)
    other.post("/api/login", json={"email": email, "password": "secret1"})
    assert c.post("/api/account/password", json={"password": "nope", "new": "secret2"}).status_code == 403
    assert c.post("/api/account/password", json={"password": "secret1", "new": "secret2"}).status_code == 204
    assert c.get("/api/me").status_code == 200 and other.get("/api/me").status_code == 401
    assert other.post("/api/login", json={"email": email, "password": "secret2"}).status_code == 200
    for _ in range(auth.PAIR_LIMIT):
        assert c.post("/api/account/delete", json={"password": "wrong"}).status_code in (403, 429)
    assert c.post("/api/account/delete", json={"password": "secret2"}).status_code == 429


def test_deleting_an_account():
    a, email = account()
    b, _ = account()
    b.post("/api/household/join", json={"code": a.post("/api/household/invite").json()["code"]})
    rid = a.post("/api/receipts", json=BILL).json()["id"]
    a.post("/api/goals", json={"name": "x", "target": 1})
    bill = b.post("/api/bills", json={"name": "Rent", "amount": 5, "due_day": 1}).json()["id"]
    a.post(f"/api/bills/{bill}/pay", json={"month": "2026-12", "receipt": BILL})
    mine = b.post("/api/receipts", json=BILL).json()["id"]
    assert a.post("/api/account/delete", json={"password": "secret1"}).status_code == 204
    assert a.get("/api/me").status_code == 401
    assert [r["id"] for r in b.get("/api/receipts").json()] == [mine] and len(b.get("/api/account").json()["members"]) == 1
    assert b.get("/api/bills").json()[0]["paid_month"] is None
    with Session(db.get_engine()) as s:
        assert s.get(db.Receipt, rid) is None
    assert a.post("/api/signup", json={"email": email, "password": "secret1"}).status_code == 201


def test_unsure_fields_are_cleared_once_checked():
    c, _ = account()
    r = c.post("/api/receipts", json={**BILL, "unsure": ["total", "date", "total"]}).json()
    assert r["unsure"] == ["total", "date"]
    assert c.put(f"/api/receipts/{r['id']}", json={**BILL, "unsure": ["total"], "reviewed": True}).json()["unsure"] == []
    assert c.post("/api/receipts", json={**BILL, "unsure": ["nope"]}).status_code == 422


def plan_of(email, today):
    with Session(db.get_engine()) as s:
        return month.plan(s, s.scalar(select(db.User).where(db.User.email == email)), today)


def test_month_plan():
    c, email = account()
    today = dt.date(2026, 6, 10)

    def spend(date, vendor, total, category="Food", **more):
        c.post("/api/receipts", json={**BILL, "date": date, "vendor": vendor, "total": total, "category": category, **more})

    p = plan_of(email, today)
    assert p["left"] is None and p["forecast"] == 0 and p["suggested_budgets"] == [] and p["days_left"] == 21
    for m in (3, 4, 5):
        spend(f"2026-0{m}-05", "Swiftlane Broadband", 900, "Internet & phone")
        spend(f"2026-0{m}-0{m}", "City Gym", 1000 + m, "Health")
        spend(f"2026-0{m}-12", "Corner Shop", 310 * m)  # too different each month for a bill
    spend("2026-06-05", "Swiftlane Broadband", 900, "Internet & phone")
    spend("2026-06-09", "Corner Shop", 600)
    spend("2026-06-09", "Abroad", 5, currency="$")
    spend("2026-06-09", "Corner Shop", None)
    c.post("/api/month/income", json={"name": "Salary", "amount": 20000})
    extra = c.post("/api/month/income", json={"name": "Bonus", "amount": 500, "month": "2026-06"}).json()
    c.post("/api/month/income", json={"name": "Later", "amount": 9999, "month": "2026-07"})
    c.post("/api/bills", json={"name": "Rent", "amount": 8000, "category": "Rent", "due_day": 28})
    c.post("/api/bills", json={"name": "City Gym Ltd", "category": "Health", "due_day": 4})  # varies, so the usual amount counts
    c.post("/api/bills", json={"name": "Mystery", "due_day": 4})
    goal = c.post("/api/goals", json={"name": "Trip", "target": 9000}).json()["id"]
    c.post(f"/api/goals/{goal}/entries", json={"amount": 1000, "date": "2026-06-02"})
    c.put("/api/budget", json={"cat_limits": {"Food": 900, "Health": 5000}})

    p = plan_of(email, today)
    assert (p["income"], p["spent"], p["bills_to_pay"], p["bills_without_amount"], p["put_into_goals"]) == (20500, 1500, 9004, 1, 1000)
    assert p["left"] == 8996 and p["left_per_day"] == round(8996 / 21, 2) and p["not_included_no_exchange_rate"] == {"$": 5}
    # 1500 now and 600 + 900 without bills in 10 days, held back by the calmer months before, for 20 more days.
    daily = (1500 + (900 * 3 + 310 * 12) / 92 * 10) / 20
    assert p["forecast"] == round(1500 + 9004 + daily * 20, 2)
    assert [b["category"] for b in p["budgets_at_risk"]] == ["Food"]
    assert [(b["name"], b["amount"], b["due_day"], b["months"]) for b in p["looks_like_bills"]] == [("Swiftlane Broadband", 900, 5, 4)]
    assert {b["category"]: b["suggested"] for b in p["suggested_budgets"]} == {"Food": 1300, "Internet & phone": 900, "Health": 1100}
    assert p["based_on_months"] == ["2026-03", "2026-04", "2026-05"]

    c.delete(f"/api/month/income/{extra['id']}")
    assert plan_of(email, today)["income"] == 20000
    assert c.put(f"/api/month/income/{extra['id']}", json={"name": "x", "amount": 1}).status_code == 404
    assert c.post("/api/month/income", json={"name": "x", "amount": -1}).status_code == 422
    other, mail_ = account()
    salary = p["incomes"][0]["id"]
    assert other.delete(f"/api/month/income/{salary}").status_code == 404 and plan_of(mail_, today)["income"] == 0


def test_a_bill_from_a_saved_payment():
    c, _ = account()
    now = c.post("/api/receipts", json={**BILL, "date": dt.date.today().isoformat()}).json()["id"]
    old = c.post("/api/receipts", json={**BILL, "date": "2020-01-01"}).json()["id"]
    bill = {"name": "Broadband", "due_day": 5}
    assert c.post("/api/bills", json={**bill, "receipt_id": now}).json()["paid_month"] == dt.date.today().strftime("%Y-%m")
    assert c.post("/api/bills", json={**bill, "receipt_id": old}).json()["paid_month"] is None
    assert account()[0].post("/api/bills", json={**bill, "receipt_id": now}).status_code == 404


def test_splitting_a_bill():
    c, email = account()
    today = dt.date(2026, 6, 10)
    ravi, meera = {"name": "Ravi", "amount": 400, "paid": False}, {"name": "Meera", "amount": 300.5, "paid": True}
    bill = {**BILL, "date": "2026-06-05", "total": 1000, "splits": [ravi, meera]}
    made = c.post("/api/receipts", json=bill).json()
    assert made["total"] == 1000 and made["splits"] == [ravi, meera]
    c.post("/api/receipts", json={**bill, "vendor": "Cab", "splits": [{"name": "ravi ", "amount": 100}]})
    dollars = c.post("/api/receipts", json={**bill, "currency": "$", "splits": [ravi]}).json()

    # The own share is the same whether the others have paid back or not.
    p = plan_of(email, today)
    assert p["spent"] == 299.5 + 900 and p["not_included_no_exchange_rate"] == {"$": 600}
    assert [(o["name"], o["currency"], o["amount"], len(o["for"])) for o in p["owed_to_you"]] == [("Ravi", "₹", 500, 2), ("Ravi", "$", 400, 1)]

    assert TestClient(main.app).post("/api/receipts/settle", json={"name": "Ravi", "currency": "₹"}).status_code == 401
    other, _ = account()
    assert other.post("/api/receipts/settle", json={"name": "Ravi", "currency": "₹"}).json() == {"receipts": 0}
    assert c.post("/api/receipts/settle", json={"name": "RAVI", "currency": "₹"}).json() == {"receipts": 2}
    p = plan_of(email, today)
    assert p["spent"] == 1199.5 and [o["currency"] for o in p["owed_to_you"]] == ["$"]
    c.delete(f"/api/receipts/{dollars['id']}")
    assert plan_of(email, today)["owed_to_you"] == []

    for wrong in ({"splits": [{**ravi, "amount": 1000.5}]}, {"splits": [{**ravi, "amount": 0}]}, {"splits": [{**ravi, "name": " "}]}, {"total": None}):
        assert c.post("/api/receipts", json={**bill, **wrong}).status_code == 422


def test_warranties():
    c, email = account()
    today = dt.date(2026, 6, 10)
    for vendor, until in (("Late", "2026-07-11"), ("Last", "2026-07-10"), ("Today", "2026-06-10"), ("Over", "2026-06-09"), ("None", None)):
        assert c.post("/api/receipts", json={**BILL, "vendor": vendor, "keep_until": until}).json()["keep_until"] == until
    assert [(w["vendor"], w["days_left"]) for w in plan_of(email, today)["warranties_ending"]] == [("Today", 0), ("Last", 30)]


def test_what_stands_out():
    c, email = account()
    today = dt.date(2026, 6, 10)

    def spend(date, vendor, total, category="Food", **more):
        assert c.post("/api/receipts", json={**BILL, "date": date, "vendor": vendor, "total": total, "category": category, "items": [], **more}).status_code == 201

    for m in (3, 4, 5):
        spend(f"2026-0{m}-05", "Filmbox", 199, "Internet & phone")
        spend(f"2026-0{m}-04", "Corner Shop", 300)
        spend(f"2026-0{m}-08", "Corner Shop", 300, items=[{"name": "Milk", "qty": 2, "amount": 100}])
    assert plan_of(email, today)["stands_out"] == []  # nothing this month yet
    spend("2026-06-03", "Corner Shop", 320, items=[{"name": "milk", "qty": 1, "amount": 60}])
    spend("2026-06-05", "Filmbox", 249, "Internet & phone")
    out = plan_of(email, today)["stands_out"]
    assert [x["kind"] for x in out] == ["price", "price", "less"], out
    spend("2026-06-09", "Grand Hall", 2000)
    out = plan_of(email, today)["stands_out"]
    assert [x["kind"] for x in out] == ["price", "price", "large", "more"]
    assert out[0]["text"] == "Filmbox went up from ₹199.00 to ₹249.00." and "₹60.00, up from ₹50.00" in out[1]["text"]
    assert "Grand Hall on 9 June was ₹2,000.00" in out[2]["text"] and "₹2,320.00 on food so far, against about ₹600.00" in out[3]["text"]


def test_backup():
    c, _ = account()
    url = "data:image/jpeg;base64," + base64.b64encode(PHOTO).decode()
    made = c.post("/api/receipts", json={**BILL, "vendor": "=A/B ☕", "image": url, "splits": [{"name": "Ravi", "amount": 33}]}).json()
    c.post("/api/receipts", json={**BILL, "vendor": "No photo", "date": None})
    gone = c.post("/api/receipts", json={**BILL, "vendor": "Deleted"}).json()
    c.delete(f"/api/receipts/{gone['id']}")
    c.post("/api/bills", json={"name": "Rent", "amount": 8000, "due_day": 28})
    c.post("/api/goals", json={"name": "Trip", "target": 9000})
    c.put("/api/budget", json={"cat_limits": {"Food": 900}})
    other, _ = account()
    other.post("/api/receipts", json={**BILL, "vendor": "Private"})

    r = c.get("/api/backup")
    assert r.status_code == 200 and ".zip" in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.testzip() is None
    photo = f"photos/2026-12-09 AB {made['id']}.jpg"
    assert z.namelist() == ["receipts.csv", "everything else.json", photo] and z.read(photo) == PHOTO
    rows = list(csv.DictReader(io.StringIO(z.read("receipts.csv").decode("utf-8-sig"))))
    assert {x["Vendor"] for x in rows} == {"'=A/B ☕", "No photo"}
    row = next(x for x in rows if x["File"])
    assert (row["File"], row["My share"], row["Split with"]) == (photo, "1500.0", "Ravi 33.0")
    rest = json.loads(z.read("everything else.json"))
    assert rest["bills"][0]["name"] == "Rent" and rest["goals"][0]["name"] == "Trip" and rest["budgets"]["cat_limits"] == {"Food": 900}
    assert TestClient(main.app).get("/api/backup").status_code == 401


@pytest.mark.parametrize("url,says", [
    ('"sqlite://"', "ready"), ("DATABASE_URL='sqlite://' ", "ready"), ("", "not set"), ("my secret text", "not a database address"),
    ("postgresql://u:secret@localhost:port/x", "not a database address"), ("postgresql://u:secret@localhost:1/x", "cannot be reached")])
def test_starts_with_any_settings(monkeypatch, tmp_path, url, says):
    """As on Vercel: wrong settings or no frontend folder must not stop the server."""
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(db, "ENV_FILE", tmp_path / "none")
    db.get_engine.cache_clear()
    try:
        with TestClient(main.app) as c:
            r = c.get("/api/health")
            assert r.status_code == 200 and says in r.json()["database"] and "secret" not in r.text
            assert r.json()["ok"] == (says == "ready")
            assert c.get("/api/me").status_code == (401 if says == "ready" else 503)
    finally:
        db.get_engine.cache_clear()


def test_without_the_frontend_folder(tmp_path):
    """Vercel serves the pages itself and leaves the folder out of the server."""
    shutil.copytree(Path(main.__file__).parent, tmp_path / "backend" / "app")
    code = ("from fastapi.testclient import TestClient; from app import main; c = TestClient(main.app); "
            "print(c.get('/.env').status_code, c.get('/').status_code, c.get('/api/me').status_code)")
    out = subprocess.run([sys.executable, "-c", code], cwd=tmp_path / "backend", capture_output=True, text=True)
    assert out.stdout.split() == ["404", "404", "401"], out.stderr
