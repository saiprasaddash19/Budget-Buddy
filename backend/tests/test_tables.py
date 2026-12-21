"""Tags, exchange rates and sent budget emails in tables of their own, moving data from older versions,
and edge cases: time zones, currency changes, odd stored values."""

import datetime as dt

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from test_api import account, outbox  # noqa: F401  (first, because it points the app at a test database)

from app import db, reminders, tools

TODAY = dt.date.today()


def user_of(s, email):
    return s.scalar(select(db.User).where(db.User.email == email))


def tags_of(s, rid):
    return [tuple(r) for r in s.execute(select(db.ReceiptTag.position, db.ReceiptTag.tag).where(db.ReceiptTag.receipt_id == rid).order_by(db.ReceiptTag.position))]


def test_tags_have_their_own_table():
    c, email = account()
    rid = c.post("/api/receipts", json={"vendor": "Cafe", "total": 5, "date": f"{TODAY}", "tags": ["Trip", "Office"]}).json()["id"]
    with Session(db.get_engine()) as s:
        assert tags_of(s, rid) == [(0, "Trip"), (1, "Office")]
    c.put(f"/api/receipts/{rid}", json={"vendor": "Cafe", "total": 5, "date": f"{TODAY}", "tags": ["Office"]})
    assert c.get("/api/receipts").json()[0]["tags"] == ["Office"]
    c.post("/api/receipts/bulk", json={"ids": [rid], "action": "tag", "value": "Claim back"})
    with Session(db.get_engine()) as s:
        assert tags_of(s, rid) == [(0, "Office"), (1, "Claim back")]
        # Buddy searches tags too, though they are no longer in the receipt's row.
        tool = tools.CHAT["search_receipts"]
        found, _ = tools.call(tool, tools.Context(s, user_of(s, email), None), tools.parse(tool, {"text": "claim"}))
        assert [r["id"] for r in found["receipts"]] == [rid]
    c.delete(f"/api/receipts/{rid}")
    c.delete("/api/receipts/trash")
    with Session(db.get_engine()) as s:
        assert tags_of(s, rid) == []  # gone with the receipt


def test_exchange_rates_have_their_own_table():
    c, email = account()
    a = c.put("/api/account", json={"rates": {"$": 83, "€": 90, "₹": 2}}).json()
    assert a["rates"] == {"$": 83, "€": 90}  # never one for the user's own currency
    with Session(db.get_engine()) as s:
        u = user_of(s, email)
        assert {r.currency: r.rate for r in s.scalars(select(db.ExchangeRate).where(db.ExchangeRate.user_id == u.id))} == {"$": 83, "€": 90}
    assert c.put("/api/account", json={"rates": {"$": 84}}).json()["rates"] == {"$": 84}
    # A new currency makes the old rates meaningless, unless new ones come with it.
    assert c.put("/api/account", json={"currency": "€"}).json()["rates"] == {}
    assert c.put("/api/account", json={"currency": "$", "rates": {"€": 1.1, "$": 1}}).json()["rates"] == {"€": 1.1}
    assert c.put("/api/account", json={"name": "Same"}).json()["rates"] == {"€": 1.1}


def test_data_from_older_versions_is_moved():
    c, email = account()
    rid = c.post("/api/receipts", json={"vendor": "Old", "total": 5, "date": f"{TODAY}", "tags": ["Kept"]}).json()["id"]
    broken = c.post("/api/receipts", json={"vendor": "Broken", "total": 1, "date": f"{TODAY}"}).json()["id"]
    c.put("/api/account", json={"rates": {"€": 90}})
    _, oemail = account()
    with Session(db.get_engine()) as s:
        uid = user_of(s, email).id
        # What an older version wrote: comma-separated tags, and rates as JSON (some of them nonsense).
        s.execute(update(db.Receipt).where(db.Receipt.id == rid).values(old_tags=" Trip,Kept, ,Trip,%s" % ("x" * 40)))
        s.execute(update(db.User).where(db.User.id == uid).values(old_rates='{"$": 83, "₹": 1, "€": 95, "£": "x", "¥": -2, "Fr": true}'))
        s.execute(update(db.User).where(db.User.email == oemail).values(old_rates="not json"))
        s.commit()
    for _ in range(2):  # moving again changes nothing
        db.migrate(db.get_engine())
        with Session(db.get_engine()) as s:
            assert tags_of(s, rid) == [(0, "Kept"), (1, "Trip"), (2, "x" * 30)]
            assert tags_of(s, broken) == []
            assert s.scalar(select(db.Receipt.old_tags).where(db.Receipt.id == rid)) == ""
            u = user_of(s, email)
            assert u.rate_map == {"$": 83, "€": 90} and u.old_rates is None  # what the new version saved wins
            assert user_of(s, oemail).old_rates is None and user_of(s, oemail).rate_map == {}
    with db.get_engine().connect() as conn:
        names = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'"))} if conn.dialect.name == "sqlite" else None
    assert names is None or "ix_receipts_user_date" in names


def test_budget_emails_remember_what_was_sent(outbox, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")
    c, email = account()
    c.put("/api/account", json={"email_budgets": True})
    c.put("/api/budget", json={"cat_limits": {"Food": 100}})
    c.post("/api/receipts", json={"vendor": "Shop", "total": 85, "date": f"{TODAY}", "category": "Food"})
    with Session(db.get_engine()) as s:
        uid = user_of(s, email).id
        s.add(db.BudgetMail(user_id=uid, month="2001-01", budget="category:Food", level=100))  # an old month
        s.commit()
        reminders.send_budget_alerts(s, TODAY)
        s.commit()
        rows = [tuple(r) for r in s.execute(select(db.BudgetMail.month, db.BudgetMail.budget, db.BudgetMail.level).where(db.BudgetMail.user_id == uid))]
        assert rows == [(f"{TODAY:%Y-%m}", "category:Food", 80)]
        c.post("/api/receipts", json={"vendor": "Shop", "total": 30, "date": f"{TODAY}", "category": "Food"})
        reminders.send_budget_alerts(s, TODAY)
        reminders.send_budget_alerts(s, TODAY)  # once for each level
        s.commit()
        assert s.scalar(select(db.BudgetMail.level).where(db.BudgetMail.user_id == uid)) == 100
    assert [m[1] for m in outbox if m[0] == email] == ["Your Food budget is at 80%", "Your Food budget is used up"]


def test_time_zones():
    c, email = account()
    assert c.put("/api/account", json={"timezone": "Asia/Kolkata"}).json()["timezone"] == "Asia/Kolkata"
    for bad in ("Mars/Base", "../../etc/passwd", "", "x" * 65):
        assert c.put("/api/account", json={"timezone": bad}).status_code == 422, bad
    with Session(db.get_engine()) as s:
        u = user_of(s, email)
        # 25 hours apart, so it is never the same day in both.
        u.timezone = "Pacific/Kiritimati"
        ahead = db.today_for(u)
        u.timezone = "Pacific/Pago_Pago"
        assert db.today_for(u) < ahead
        u.timezone = "Nowhere/Gone"  # saved by an older server, or no longer known
        assert db.today_for(u) == dt.date.today() and db.today_for(None) == dt.date.today()


@pytest.mark.parametrize("stored", ["garbage", ":", f"{TODAY}:x", f"{TODAY}:-1", None, f"{TODAY}:2"])
def test_odd_counts_of_summary_emails(outbox, monkeypatch, stored):
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")
    c, email = account()
    with Session(db.get_engine()) as s:
        user_of(s, email).manual_mail = stored
        s.commit()
    assert c.post("/api/summary/email").status_code == 200
    with Session(db.get_engine()) as s:
        assert user_of(s, email).manual_mail == f"{TODAY}:{3 if stored == f'{TODAY}:2' else 1}"
    assert c.post("/api/summary/email").status_code == (429 if stored == f"{TODAY}:2" else 200)


def test_deleting_an_account_takes_the_new_tables_with_it():
    c, email = account()
    c.put("/api/account", json={"rates": {"$": 83}})
    c.post("/api/receipts", json={"vendor": "Cafe", "total": 5, "date": f"{TODAY}", "tags": ["Trip"]})
    with Session(db.get_engine()) as s:
        uid = user_of(s, email).id
    assert c.post("/api/account/delete", json={"password": "secret1"}).status_code == 204
    with Session(db.get_engine()) as s:
        assert s.scalar(select(db.ExchangeRate).where(db.ExchangeRate.user_id == uid)) is None
        assert s.scalar(select(db.ReceiptTag).join(db.Receipt).where(db.Receipt.user_id == uid)) is None

