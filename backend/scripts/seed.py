"""Load the sample receipts into a demo account.

Only the demo account is touched; its receipts, bills, budgets, goals, income and year plan are reset each time.

Usage (from the backend/ folder):
    python -m scripts.seed
"""

import json
import sys
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.auth import hasher
from app.db import Bill, Budget, CategoryBudget, DatabaseNotConfigured, Goal, GoalEntry, Income, Receipt, User, YearPlan, get_engine
from app.year import QuizIn, save_quiz

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
EMAIL, PASSWORD = "demo@example.com", "demo1234"
LIMITS = {"UPI": 5000, "Card": 6000, "Cash": 2000}
CATEGORY_LIMITS = {"Food": 4000, "Shopping": 4000, "Travel": 2500}
NOTES = {  # sample: (tags, note)
    "electronics-01.jpg": ("warranty,gadgets", "Headphones have a 2 year warranty. Keep the box."),
    "shoes-01.jpg": ("gift", "Birthday present for Asha"),
    "cab-01.jpg": ("office", "Client visit, claim back"),
    "restaurant-01.jpg": ("office", "Team lunch"),
}
# name, amount, category, payment, due day, sample that paid it
BILLS = [
    ("Maple Court Residency", 15700, "Rent", "Other", 1, "rent-01.jpg"),
    ("Swiftlane Broadband", 942.82, "Internet & phone", "Card", 5, "internet-02.jpg"),
    ("Brightgrid Power Co.", None, "Electricity", "UPI", 12, None),
    ("Pocketwave Mobile", 299, "Internet & phone", "UPI", 19, None),
    ("City Gym", 1200, "Health", "Card", 28, None),
]
# name, target, due in this many days, amounts put in (this month first)
GOALS = [("Goa trip", 40000, 150, [3000, 5000, 5000]), ("New laptop", 65000, None, [0, 8000, 4500])]
SPLITS = {"restaurant-01.jpg": [("Ravi", 500), ("Meera", 500)]}  # sample: what others owe for it
WARRANTIES = {"electronics-01.jpg": 730, "shoes-01.jpg": 60}  # sample: days from its date
INCOME = ("Salary", 45000)
QUIZ = {"work": "salaried", "replies": [{"question": q, "choice": 1} for q in ("sale", "payday", "goal")], "vacations": [5, 10], "trip": "comfortable"}
# A payment without a photo in each of the last three months, which the home page offers to add as a bill
REPEATING = {"vendor": "Streambox", "total": 499, "category": "Other", "payment": "Card", "confidence": 1, "reviewed": True}


def repeating(user_id: int) -> list[Receipt]:
    last = date.today().replace(day=1)
    days = []
    for _ in range(3):
        last = (last - timedelta(days=1)).replace(day=1)
        days.append(last.replace(day=8))
    return [Receipt(user_id=user_id, date=d, **REPEATING) for d in days]


def main() -> None:
    samples = json.loads((SAMPLES / "samples.json").read_text(encoding="utf-8"))
    try:
        engine = get_engine()
    except DatabaseNotConfigured as e:
        sys.exit(str(e))
    except OperationalError as e:
        sys.exit(f"Cannot use the database: {e.orig}")
    with Session(engine) as db:
        user = db.scalar(select(User).where(User.email == EMAIL))
        if not user:
            user = User(email=EMAIL, name="Demo", password_hash=hasher.hash(PASSWORD))
            db.add(user)
            db.flush()
        for table in (Bill, Receipt, Budget, CategoryBudget, Goal, Income, YearPlan):
            db.execute(delete(table).where(table.user_id == user.id))
        db.add_all(repeating(user.id))
        db.flush()
        db.add(Income(user_id=user.id, name=INCOME[0], amount=INCOME[1]))
        stored = {}
        for s in samples:
            file = s.pop("file")
            tags, note = NOTES.get(file, ("", ""))
            image = (SAMPLES / file).read_bytes()
            lines = s.pop("items", None)
            others = [{"name": n, "amount": a, "paid": False} for n, a in SPLITS.get(file, [])]
            s["date"] = s["date"] and date.fromisoformat(s["date"])
            keep = file in WARRANTIES and s["date"] + timedelta(days=WARRANTIES[file])
            stored[file] = Receipt(user_id=user.id, keep_until=keep or None, splits=json.dumps(others) if others else None, image=image, tags=tags, note=note, items=lines and json.dumps(lines, ensure_ascii=False),
                                   image_type="application/pdf" if file.endswith(".pdf") else "image/jpeg", **s)
            db.add(stored[file])
            db.flush()  # one at a time, so ids follow the order in the file
        db.add_all(Budget(user_id=user.id, payment=p, monthly_limit=v) for p, v in LIMITS.items())
        db.add_all(CategoryBudget(user_id=user.id, category=c, monthly_limit=v) for c, v in CATEGORY_LIMITS.items())
        for name, amount, category, payment, due_day, paid_by in BILLS:
            receipt = stored.get(paid_by)
            db.add(Bill(user_id=user.id, name=name, amount=amount, category=category, payment=payment, due_day=due_day,
                        receipt_id=receipt and receipt.id, paid_month=receipt and receipt.date.strftime("%Y-%m")))
        today = date.today()
        for name, target, days, amounts in GOALS:
            goal = Goal(user_id=user.id, name=name, target=target, due=days and today + timedelta(days=days))
            goal.entries = [GoalEntry(date=today - timedelta(days=31 * n), amount=a) for n, a in enumerate(amounts) if a]
            db.add(goal)
        db.commit()
        save_quiz(db, user, QuizIn(**QUIZ))
    print(f"Loaded {len(samples) + 3} sample receipts and {len(BILLS)} bills. Sign in as {EMAIL} / {PASSWORD}")


if __name__ == "__main__":
    main()
