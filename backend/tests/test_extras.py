"""The investment share and the 12-hour spending reminders."""

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from test_api import BILL, account, outbox  # noqa: F401  (first, because it points the app at a test database)

from app import db, nudges

ENDPOINT = "https://fcm.googleapis.com/fcm/send/"
KEYS = {"p256dh": "key", "auth": "secret"}


def test_investment_share_is_kept_out_of_money_left():
    c, _ = account()
    c.post("/api/month/income", json={"name": "Salary", "amount": 50000})
    assert c.put("/api/investments/share", json={"percent": 20}).status_code == 200
    m = c.get("/api/month").json()
    assert m["investing"] == {"percent": 20, "target": 10000, "done": 0, "to_go": 10000, "set_aside": 10000}
    assert m["left"] == 40000
    made = c.post("/api/investments", json={"amount": 12000, "kind": "Gold"}).json()
    assert made["by_kind"] == {"Gold": 12000}
    assert c.get("/api/month").json()["left"] == 38000  # more than planned was invested
    other, _ = account()
    entry = made["entries"][0]["id"]
    assert other.delete(f"/api/investments/{entry}").status_code == 404
    assert c.delete(f"/api/investments/{entry}").json()["total"] == 0
    assert c.put("/api/investments/share", json={"percent": 101}).status_code == 422


def test_reminders_every_12_hours(monkeypatch):
    pushed = []
    monkeypatch.setattr(nudges, "webpush", lambda sub, data, **kw: pushed.append((sub["endpoint"], data)))
    with Session(db.get_engine()) as s:
        s.execute(db.PushDevice.__table__.delete())
        s.commit()
    c, email = account()
    assert c.post("/api/nudges/devices", json={"endpoint": "https://evil.example.com/x", "keys": KEYS}).status_code == 422
    assert c.post("/api/nudges/devices", json={"endpoint": ENDPOINT + email, "keys": KEYS}).json()["devices"] == 1
    c.post("/api/receipts", json=BILL)

    def run(hours):
        with Session(db.get_engine()) as s:
            return nudges.send_nudges(s, db.utcnow() + dt.timedelta(hours=hours))

    assert run(0) == 1 and "You added 1 spend " in pushed[-1][1]
    assert run(1) == 0
    assert run(13) == 1 and "Nothing added" in pushed[-1][1]
    c.post("/api/nudges/devices/remove", json={"endpoint": ENDPOINT + email})
    assert run(26) == 0


def test_cron_needs_the_secret(monkeypatch):
    c, _ = account()
    assert c.get("/api/cron/spend-reminder").status_code == 401
    monkeypatch.setenv("CRON_SECRET", "s3")
    assert c.get("/api/cron/spend-reminder", headers={"Authorization": "Bearer s3"}).status_code == 200


def test_notification_key_is_made_once():
    c, _ = account()
    first = c.get("/api/nudges").json()["public_key"]
    assert len(first) == 87 and c.get("/api/nudges").json()["public_key"] == first
    with Session(db.get_engine()) as s:
        assert len(s.scalars(select(db.AppKey)).all()) == 1
