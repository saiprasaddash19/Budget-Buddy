"""The quiz, the year plan and "Can I buy it?"."""

import datetime as dt

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from test_api import account, outbox  # noqa: F401  (first, because it points the app at a test database)
from test_assistant import ai, run, say  # noqa: F401

from app import db, year
from fake_gemini import text

QUIZ = {"work": "salaried", "replies": [{"question": q, "choice": 1} for q in ("wants", "month_end", "surprise")], "vacations": [5, 10], "trip": "big", "income": 50000}
TODAY = dt.date.today()


def plan_for(email, goal):
    with Session(db.get_engine()) as s:
        user = s.scalar(select(db.User).where(db.User.email == email))
        return year.save_quiz(s, user, year.QuizIn(**QUIZ, goal=goal))


def test_year_plan():
    c, _ = account()
    assert c.get("/api/year").json()["answers"] is None and not c.get("/api/year").json()["skipped"]
    assert c.put("/api/year", json={**QUIZ, "income": None}).status_code == 422
    y = c.put("/api/year", json=QUIZ).json()
    assert len(y["months"]) == 12 and y["months"][0]["month"] == f"{TODAY:%Y-%m}" and y["personality"]["kind"] == "balancer"
    [other], [trip] = ({m["budget"] for m in y["months"] if m["vacation"] == v} for v in (False, True))
    assert {int(m["month"][5:]) for m in y["months"] if m["vacation"]} == {5, 10}
    assert trip == pytest.approx(2 * other, rel=0.02) and other < 50000 * 0.8 < trip
    assert y["income_in_total"] == 600000 and 120000 <= y["saved_in_total"] < 122000  # a fifth
    # The salary is the income on the home page. It can be changed, but is not added twice.
    assert c.put("/api/year", json={**QUIZ, "income": 60000}).json()["income"] == 60000
    assert [i["amount"] for i in c.get("/api/month").json()["incomes"]] == [60000]


def test_changing_a_month_and_spending():
    c, _ = account()
    now = c.put("/api/year", json=QUIZ).json()["this_month"]
    c.post("/api/receipts", json={"date": now + "-01", "total": 700, "category": "Food", "confidence": 1})
    before = c.get("/api/year").json()
    y = c.put("/api/year/months", json={"month": now, "budget": 1000}).json()
    assert (y["months"][0]["budget"], y["months"][0]["spent"], y["months"][1]["spent"]) == (1000, 700, None)
    assert y["saved_in_total"] == pytest.approx(before["saved_in_total"] + before["months"][0]["budget"] - 1000)
    assert c.put("/api/year/months", json={"month": "2001-01", "budget": 1}).status_code == 404
    assert c.put("/api/year/months", json={"month": now, "budget": 0}).status_code == 422
    other, _ = account()
    assert other.get("/api/year").json()["answers"] is None
    assert other.put("/api/year/months", json={"month": now, "budget": 5}).status_code == 404


def test_a_car_is_planned_for():
    c, email = account()
    y = plan_for(email, {"name": "Car", "price": 1_000_000, "upfront": 20, "saved": 20000, "months": 12})
    [g], last = y["goals"], y["months"][-1]["month"]
    assert g["target"] == 200000 and f"{g['due']:%Y-%m}" == last
    assert g["ready"] == last and not g["late"] and y["saved_in_total"] >= 180000
    assert c.get("/api/month").json()["put_into_goals"] == 0  # what was saved before isn't this month's money
    # Too much for the salary: half of it is kept for living, and the page says what is missing.
    y = plan_for(email, {"name": "House", "price": 5_000_000})
    house = next(g for g in y["goals"] if g["name"] == "House")
    assert y["saved_in_total"] < 303000 and house["late"] and house["missing_at_the_end"] > 4_000_000


def test_a_goal_before_the_end_of_the_year():
    _, email = account()
    y = plan_for(email, {"name": "Laptop", "price": 90000, "months": 4})
    assert y["goals"][0]["ready"] == y["months"][3]["month"] and not y["goals"][0]["late"]
    normal = [m["budget"] for m in y["months"] if not m["vacation"]]
    assert normal[0] < normal[-1]  # only the months before it are tighter


def test_bills_are_paid_in_every_month():
    holidays = [n in (4, 9) for n in range(12)]
    for bills in (0, 30000, 49000, 80000):
        months = year.split_year([50000] * 12, 50000, bills, [], 0.2, "big", holidays)
        assert sum(months) <= 600000 and min(months) >= min(bills, 49900) and months[4] >= months[0]
    assert len(set(year.split_year([50000] * 12, 50000, 0, [], 0.2, "big", [False] * 12))) == 1
    assert all(m > 0 for m in year.split_year([0.01] * 12, 0.01, 0, [], 0.2, "big", holidays))


def test_can_i_buy_it():
    c, email = account()

    def ask(**a):
        return c.post("/api/year/afford", json={"salary": 50000, "price": 120000, **a}).json()

    r = ask()
    assert (r["answer"], r["per_month"], r["percent_of_salary"], r["highest_price_in_time"]) == ("yes", 10000, 20, 300000)
    assert ask(price=270000)["answer"] == "tight"
    assert (r := ask(price=600000))["answer"] == "no" and r["possible_in_months"] == 24
    assert (r := ask(price=600000, upfront=20))["answer"] == "yes" and r["rest_to_borrow"] == 480000
    assert (r := ask(price=100, saved=200))["answer"] == "yes" and r["per_month"] == 0
    c.post("/api/bills", json={"name": "Rent", "amount": 45000, "due_day": 1, "category": "Rent"})
    assert (r := ask())["answer"] == "no" and r["possible_in_months"] is None
    assert run(email, "can_i_buy", salary=50000, price=120000)["answer"] == "no"
    assert c.post("/api/year/afford", json={"salary": 0, "price": 1}).status_code == 422


def test_skipping():
    c, _ = account()
    assert c.post("/api/year/skip").status_code == 204 and c.post("/api/year/skip").status_code == 204
    assert c.get("/api/year").json()["skipped"]
    c.put("/api/year", json=QUIZ)
    c.post("/api/year/skip")
    assert c.get("/api/year").json()["answers"]


@pytest.mark.parametrize("bad", [{"vacations": [13]}, {"vacations": [1, 2, 3, 4, 5]}, {"replies": []}, {"income": -1}, {"goal": {"name": " ", "price": 5}}])
def test_bad_answers(bad):
    c, _ = account()
    assert c.put("/api/year", json={**QUIZ, **bad}).status_code == 422


def test_buddy_knows_the_user(ai):  # noqa: F811
    c, email = account()
    ai.replies = [[text("Hi")], [text("Hi")]]
    say(c, "Hello")
    run(email, "make_year_plan", **{**QUIZ, "replies": [{**r, "choice": 2} for r in QUIZ["replies"]]})
    say(c, "Hello")
    first, second = (r["system_instruction"] for r in ai.requests)
    assert "About this user" not in first and "spontaneous" in second
    assert run(email, "get_year_plan")["personality"]["kind"] == "free"
