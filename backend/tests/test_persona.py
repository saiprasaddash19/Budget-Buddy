"""The model behind the quiz: what it asks, what it concludes and how it learns."""

import datetime as dt
import json
import random

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from test_api import account, outbox  # noqa: F401  (first, because it points the app at a test database)
from test_assistant import run
from test_year import QUIZ

from app import db, persona
from scripts import train_persona


def ask(c, replies=(), work="salaried", **more):
    return c.post("/api/year/question", json={"work": work, "replies": [{"question": k, "choice": v} for k, v in replies], **more}).json()["question"]


def interview(c, choice, **more):
    said = []
    while q := ask(c, said, **more):
        said.append((q["id"], choice))
    return said


def test_the_quiz_adapts():
    c, _ = account()
    first = ask(c, income=50000)
    assert first["personal"] and len(first["options"]) == 3
    # The next question depends on the work and on the answers.
    assert ask(c, work="student")["id"] == "pocket" and ask(c, work="self")["id"] == "slow_month"
    said = interview(c, 2, income=50000)
    assert persona.LEAST <= len(said) <= persona.MOST and len(dict(said)) == len(said)
    y = c.put("/api/year", json={**QUIZ, "replies": [{"question": k, "choice": v} for k, v in said]}).json()
    assert y["personality"]["kind"] == "free" and 99 <= sum(m["percent"] for m in y["personality"]["mix"]) <= 101
    # Taking it again brings other questions first.
    assert ask(c)["id"] not in dict(said)
    for bad in ([("wants", 3)], [("nothing", 1)], [("wants", 1), ("wants", 2)]):
        r = c.post("/api/year/question", json={"work": "home", "replies": [{"question": k, "choice": v} for k, v in bad]})
        assert r.status_code == 422


def test_questions_about_the_users_own_life():
    c, email = account()
    last = dt.date.today().replace(day=1) - dt.timedelta(days=1)
    for n in range(6):
        c.post("/api/receipts", json={"date": str(last.replace(day=n + 1)), "vendor": "<b>Book {shop}", "total": 500, "category": "Shopping", "confidence": 1})
    c.post("/api/goals", json={"name": "Goa {trip}", "target": 100})
    with Session(db.get_engine()) as s:
        facts = persona._facts(s, s.scalar(select(db.User).where(db.User.email == email)), 42000, dt.date.today())
    assert facts == {"amount": "₹4,000", "category": "shopping", "shop": "<b>Book {shop}", "goal": "Goa {trip}"}
    texts, said = [], []
    while q := ask(c, said, income=42000):
        texts.append(q["text"])
        said.append((q["id"], len(said) % 3))
    assert any("Goa {trip}" in t or "₹4,000" in t for t in texts)
    other, _ = account()
    assert "goal" not in dict(interview(other, 1)) and "shop" not in dict(interview(other, 1))


def test_spending_counts_too():
    c, _ = account()
    middle = {**QUIZ, "replies": [{"question": k, "choice": 1} for k in ("wants", "track", "friends")]}
    before = c.put("/api/year", json=middle).json()["personality"]
    assert before["kind"] == "balancer" and not before["seen"]
    today = dt.date.today()
    for n in (1, 2):
        month = persona._back(today, n)
        for d in range(1, 8):
            c.post("/api/receipts", json={"date": f"{month}-0{d}", "total": 30000 if d == 7 else 4500, "category": "Shopping", "confidence": 1})
    after = c.get("/api/year").json()["personality"]
    assert "You spend nearly all of your income or more" in after["seen"]
    free = lambda p: next(m["percent"] for m in p["mix"] if m["kind"] == "free")
    assert free(after) > free(before)


def test_learning_helps():
    """On made-up people who don't follow the starting estimates."""
    runs = [train_persona.compare(seed, test_on=800) for seed in range(6)]
    fixed, adapting, learned = (sum(r[n] for r in runs) / len(runs) for n in range(3))
    assert learned > adapting + 0.02 and learned > fixed + 0.02
    for table in persona.fit([{"wants": 2}] * 500)["tables"].values():
        assert all(sum(row) == pytest.approx(1) and min(row) > 0 for row in table)


def test_learning_from_the_database():
    with Session(db.get_engine()) as s:
        s.execute(delete(db.LearnedModel))
        s.execute(delete(db.YearPlan))
        s.commit()
    rnd, people = random.Random(1), []
    for n in range(persona.MIN_PEOPLE):
        with Session(db.get_engine()) as s:  # so many sign-ups at once would be stopped
            s.execute(delete(db.Attempt))
            s.commit()
        c, email = account()
        people.append(email)
        c.put("/api/year", json={**QUIZ, "replies": [{"question": k, "choice": rnd.randrange(3)} for k in ("wants", "track", "unused")]})
        with Session(db.get_engine()) as s:
            assert bool(s.get(db.LearnedModel, persona.NAME)) == (n == persona.MIN_PEOPLE - 1)
    with Session(db.get_engine()) as s:
        row = s.get(db.LearnedModel, persona.NAME)
        assert row.people == persona.MIN_PEOPLE and not any(e in row.params for e in people)
        assert persona.load(s)["tables"]["wants"] != persona.BANK["wants"].table
        s.delete(row)
        s.commit()


def test_plans_from_the_first_version():
    c, email = account()
    c.put("/api/year", json=QUIZ)
    with Session(db.get_engine()) as s:
        row = s.scalar(select(db.YearPlan).join(db.User, db.User.id == db.YearPlan.user_id).where(db.User.email == email))
        row.answers = json.dumps({"work": "student", "wants": "wait", "month_end": "left", "surprise": "savings", "vacations": [5], "trip": "simple"})
        s.commit()
    y = c.get("/api/year").json()
    assert y["personality"]["kind"] == "planner" and {"question": "wants", "choice": 0} in y["answers"]["replies"]
    assert c.put("/api/year", json={**y["answers"], "goal": {"name": "Car", "price": 5}}).status_code == 200
    assert run(email, "get_quiz_question", work="student")["question"]["options"]
