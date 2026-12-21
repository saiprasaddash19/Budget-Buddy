"""Going over a budget takes it off the next month, and goals of every kind."""

import datetime as dt
import re
from pathlib import Path

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from test_api import account, outbox  # noqa: F401  (first, because it points the app at a test database)
from test_year import QUIZ

from app import db, goals

TODAY = dt.date.today()
LAST = TODAY.replace(day=1) - dt.timedelta(days=1)


def test_overspending_comes_off_the_next_month():
    c, email = account()
    c.put("/api/budget", json={"limits": {"UPI": 1000}, "cat_limits": {"Food": 500, "Travel": 400}}).raise_for_status()
    for total, cat in ((1200, "Food"), (100, "Travel")):
        c.post("/api/receipts", json={"date": f"{LAST}", "total": total, "category": cat, "payment": "UPI", "confidence": 1})
    # Budgets set this month did not exist last month, so nothing is taken off yet.
    assert c.get("/api/budget").json()["carried"] == {"payment": {}, "category": {}}
    with Session(db.get_engine()) as s:
        uid = s.scalar(select(db.User.id).where(db.User.email == email))
        for table in (db.Budget, db.CategoryBudget):
            s.execute(update(table).where(table.user_id == uid).values(since=f"{LAST:%Y-%m}"))
        s.commit()
    # Over by 300 on UPI, and by 700 on food, which is more than 30% of 500.
    assert c.get("/api/budget").json()["carried"] == {"payment": {"UPI": 300}, "category": {"Food": 150}}
    c.post("/api/receipts", json={"date": f"{TODAY}", "total": 400, "category": "Food", "payment": "UPI", "confidence": 1})
    [risk] = c.get("/api/month").json()["budgets_at_risk"]
    assert (risk["category"], risk["limit"], risk["taken_off"]) == ("Food", 350, 150)
    # It can be turned off.
    assert c.put("/api/account", json={"carry_over": False}).json()["carry_over"] is False
    assert c.get("/api/budget").json()["carried"] == {"payment": {}, "category": {}}


def test_the_year_plan_takes_overspending_off_later_months():
    c, _ = account()
    y = c.put("/api/year", json=QUIZ).json()
    first, second = y["months"][0], y["months"][1]
    assert first["to_spend"] == first["budget"] and second["taken_off"] == 0
    c.post("/api/receipts", json={"date": f"{TODAY}", "total": first["budget"] * 2, "category": "Shopping", "confidence": 1})
    y2 = c.get("/api/year").json()
    a, b, rest = y2["months"][0], y2["months"][1], y2["months"][2]
    assert a["over"] == pytest.approx(first["budget"])
    assert b["taken_off"] == pytest.approx(b["budget"] * 0.3, abs=0.01) and b["to_spend"] == pytest.approx(b["budget"] * 0.7, abs=0.01)
    assert rest["taken_off"] > 0  # what did not fit in one month goes on to the next
    # Overspending is paid back from later budgets, so the year's savings drop only by what is not yet won back.
    assert y2["saved_in_total"] == pytest.approx(y["saved_in_total"] - y2["not_taken_off"], abs=1)
    c.put("/api/account", json={"carry_over": False})
    y3 = c.get("/api/year").json()
    assert y3["months"][1]["taken_off"] == 0 and y3["saved_in_total"] == pytest.approx(y["saved_in_total"] - first["budget"], abs=1)


@pytest.mark.parametrize("name, kind", [
    ("Recliner sofa", "home"), ("Start a bakery business", "business"), ("Money set aside for a rainy day", "safety"),
    ("Goa trip", "travel"), ("New laptop", "buy"), ("MBA fees", "learning"), ("Sister's wedding", "family"),
    ("Gym membership", "health"), ("Something nice", "other"), ("Café of my own", "business"),
])
def test_goal_kinds_are_guessed(name, kind):
    assert goals.guess(name) == kind


def test_goals_keep_their_kind():
    c, _ = account()
    g = c.post("/api/goals", json={"name": "Recliner sofa", "target": 45000}).json()
    assert g["kind"] == "home"
    g = c.put(f"/api/goals/{g['id']}", json={"name": "Recliner sofa", "target": 45000, "kind": "buy"}).json()
    assert g["kind"] == "buy"
    # Left out, as Buddy may, the sort stays as it was.
    assert c.put(f"/api/goals/{g['id']}", json={"name": "Recliner sofa", "target": 50000}).json()["kind"] == "buy"
    assert c.post("/api/goals", json={"name": "x", "target": 5, "kind": "nope"}).status_code == 422


def test_goal_words_match_the_page():
    """goals.js guesses the sort while the user types, with the same words in the same order."""
    js = (Path(__file__).parents[2] / "frontend/js/goals.js").read_text(encoding="utf-8")
    block = js.split("const GOAL_WORDS = [")[1].split("\n];")[0]
    found = {k: re.findall(r"'([^']+)'", words) for k, words in re.findall(r"\['(\w+)', \[([^\]]*)\]\]", block)}
    assert list(found.items()) == [(k, v) for k, v in goals.TYPES.items() if v]
