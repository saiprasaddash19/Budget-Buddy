"""A small machine learning model of how someone handles money.

It is a latent class model: everybody is a mix of three kinds (planner, balancer, free), and each
kind gives each answer with some probability. What the quiz is told and what the receipts show are
combined with Bayes' rule into a percentage for every kind.

- The quiz adapts: next_question() asks what is expected to tell the most about this user, and
  fills in their own income, shops, categories and goals.
- It learns: fit() improves the probabilities with expectation maximisation from everyone's answers.
  It starts from the estimates below, which count as much as PRIOR_PEOPLE people of each kind, so
  a few odd answers change little. Only those totals are stored, in the table `models`.

Plain Python on purpose: libraries such as scikit-learn are too large for Vercel, and not needed here.
"""

import datetime as dt
import json
import logging
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import CategoryBudget, Goal, GoalEntry, Income, LearnedModel, Receipt, User, YearPlan, utcnow
from .money import Totals, money, share
from .month import HISTORY, _back, _days

KINDS = ["planner", "balancer", "free"]
NAME = "persona"
LEAST, MOST = 3, 6  # questions about habits in one quiz
SURE = 0.85  # stop asking from here
PRIOR_PEOPLE = 30
MIN_PEOPLE = 20  # with fewer answers than this nothing is learned
MAX_PEOPLE = 2000
log = logging.getLogger("uvicorn.error")

# How likely each kind is to choose the first (careful), second and third (free) option.
STRONG = [[0.74, 0.21, 0.05], [0.2, 0.62, 0.18], [0.05, 0.25, 0.7]]
MEDIUM = [[0.62, 0.28, 0.1], [0.25, 0.5, 0.25], [0.12, 0.3, 0.58]]
WEAK = [[0.5, 0.33, 0.17], [0.31, 0.4, 0.29], [0.2, 0.33, 0.47]]


@dataclass
class Question:
    text: str
    options: tuple[str, str, str]  # from careful to free
    table: list[list[float]]
    work: str = ""  # only for this kind of work
    needs: str = ""  # only when this is known about the user

    @property
    def personal(self) -> bool:
        return bool(self.work or self.needs)


# Stored answers refer to these ids and to the order of the options, so never change either.
BANK = {
    "wants": Question("You see something you really want. What do you do?", ("Wait and compare prices", "Think about it for a day or two", "Buy it right away"), STRONG),
    "month_end": Question("How does a month usually end?", ("With money left over", "It just about works out", "Money runs short"), STRONG),
    "surprise": Question("A big bill comes out of nowhere. How do you pay it?", ("From my savings", "By spending less on other things", "I would have to borrow"), MEDIUM),
    "track": Question("Do you know what you spent last week?", ("Almost exactly", "Roughly", "No idea"), MEDIUM),
    "friends": Question("Friends plan an expensive evening out. What do you do?", ("I go if it fits my budget", "I go, and spend less afterwards", "I go, money comes and goes"), MEDIUM),
    "unused": Question("Do you pay for subscriptions you hardly use?", ("No, I check them", "Maybe one or two", "Probably, I never look"), WEAK),
    "payday": Question("Your salary arrives. What happens first?", ("Part of it goes to savings", "I pay the bills and see what is left", "I treat myself"), STRONG, work="salaried"),
    "raise": Question("You get a raise. What changes?", ("I save the extra money", "I save a part of it", "I live a bit better"), STRONG, work="salaried"),
    "lunch": Question("How do you handle lunch and coffee on a workday?", ("Mostly from home", "A mix of both", "I buy what I feel like"), MEDIUM, work="salaried"),
    "slow_month": Question("A month brings in much less than usual. How do you manage?", ("I have a buffer for that", "I cut back until it is better", "I get by on credit"), STRONG, work="self"),
    "good_month": Question("A month brings in far more than usual. What do you do?", ("I keep it for slow months", "I keep a part of it", "I finally treat myself"), STRONG, work="self"),
    "separate": Question("Do you keep business and private money apart?", ("Yes, in separate accounts", "Mostly", "No, it is all in one place"), MEDIUM, work="self"),
    "pocket": Question("Your money for the month arrives. How long does it last?", ("To the end, with some left", "Just about to the end", "It is gone well before"), STRONG, work="student"),
    "broke": Question("Your friends go out, but your pocket money is nearly gone. What do you do?", ("I suggest something free", "I go and spend very little", "I borrow some and go"), STRONG, work="student"),
    "eating": Question("How do you mostly eat?", ("At home or in the mess", "A mix of both", "I order in or go to cafés"), MEDIUM, work="student"),
    "family": Question("The family wants something that wasn’t planned. What happens?", ("We save for it first", "We cut something else", "We buy it and see"), STRONG, work="home"),
    "leftover": Question("Some household money is left at the end of the month. Where does it go?", ("I put it aside", "Half aside, half for a treat", "We enjoy it"), STRONG, work="home"),
    "groceries": Question("How do you shop for groceries?", ("With a list and a limit", "With a rough list", "I take what looks good"), MEDIUM, work="home"),
    "yearly": Question("How do you pay for things that come once a year, such as insurance?", ("I put a part aside each month", "I remember it in time", "It surprises me every year"), STRONG, work="retired"),
    "repair": Question("Something at home breaks and has to be replaced. How do you pay?", ("From money set aside for that", "I wait until I can afford it", "I buy it on credit"), STRONG, work="retired"),
    "gifts": Question("A birthday in the family is coming up. How do you choose a gift?", ("I planned an amount", "I decide then, within a limit", "I spend what feels right"), MEDIUM, work="retired"),
    "sale": Question("Something for {amount} is on sale, but you didn’t plan to buy it. What do you do?", ("I leave it", "I buy it if I would use it", "I take it, it’s a good price"), STRONG, needs="amount"),
    "bonus": Question("You get {amount} you didn’t expect. What do you do with it?", ("I save most of it", "Half for me, half for savings", "I buy something nice"), STRONG, needs="amount"),
    "category": Question("You spend the most on {category}. Does that fit what you want?", ("Yes, I planned it that way", "More or less", "I didn’t know that"), MEDIUM, needs="category"),
    "shop": Question("You often buy at {shop}. What is a visit like?", ("I buy what is on my list", "My list, and something extra", "I see what I like"), MEDIUM, needs="shop"),
    "goal": Question("You are saving for {goal}, and friends invite you on an expensive weekend. What do you do?", ("I stay home and keep saving", "I look for a cheaper way to join", "I go, the goal can wait"), STRONG, needs="goal"),
}
# What the receipts show, as if it were an answer: how it is described for each level, from careful to free.
SEEN = {
    "spent": (("You spend well below your income", "You spend most of your income", "You spend nearly all of your income or more"), MEDIUM),
    "big_buys": (("Few of your purchases are large", "Some of your purchases are large", "Much of your money goes to large purchases"), WEAK),
    "limits": (("You stayed within your category budgets last month", "You went over some category budgets last month", "You went over most category budgets last month"), MEDIUM),
    "saving": (("You put money into your goals every month", "You put money into your goals in some months", "You stopped putting money into your goals"), MEDIUM),
}
CLASSES = [0.3, 0.45, 0.25]  # how common each kind is


# ---------- the model ----------
def start() -> dict:
    """What the model believes before it has learned anything."""
    tables = {k: q.table for k, q in BANK.items()} | {k: table for k, (_, table) in SEEN.items()}
    return {"classes": CLASSES, "tables": tables}


def posterior(model: dict, evidence: dict[str, int]) -> list[float]:
    """How likely each kind is, given answers and observations."""
    logs = [math.log(p) + sum(math.log(model["tables"][k][n][v]) for k, v in evidence.items()) for n, p in enumerate(model["classes"])]
    top = max(logs)
    raw = [math.exp(x - top) for x in logs]
    return [x / sum(raw) for x in raw]


def _entropy(p: list[float]) -> float:
    return -sum(x * math.log(x) for x in p if x > 0)


def gain(model: dict, now: list[float], question: str) -> float:
    """How much less uncertain the answer to this question is expected to make us."""
    table, left = model["tables"][question], 0.0
    for option in range(3):
        joint = [p * row[option] for p, row in zip(now, table)]
        total = sum(joint)
        left += total * _entropy([x / total for x in joint])
    return _entropy(now) - left


def fit(people: list[dict[str, int]], rounds: int = 20) -> dict:
    """Learn from answers alone, as nobody's real kind is known (expectation maximisation).
    The starting estimates are added as made-up people, which also keeps each kind what it is."""
    base = model = start()
    groups = Counter(tuple(sorted(p.items())) for p in people if p)
    for _ in range(rounds):
        classes = [c * PRIOR_PEOPLE * 3 for c in base["classes"]]
        counts = {k: [[v * PRIOR_PEOPLE for v in row] for row in t] for k, t in base["tables"].items()}
        for person, times in groups.items():
            for n, p in enumerate(posterior(model, dict(person))):
                classes[n] += p * times
                for k, v in person:
                    counts[k][n][v] += p * times
        model = {"classes": [c / sum(classes) for c in classes], "tables": {k: [[v / sum(row) for v in row] for row in t] for k, t in counts.items()}}
    return model


def load(db: Session) -> dict:
    """The learned model. Questions added since it was learned keep their starting estimate."""
    row, base = db.get(LearnedModel, NAME), start()
    if not row:
        return base
    learned = json.loads(row.params)
    return {"classes": learned["classes"], "tables": {k: learned["tables"].get(k, t) for k, t in base["tables"].items()}}


# ---------- one user ----------
def replies_of(answers: dict) -> dict[str, int]:
    """Question: chosen option. Plans from before this model named three answers instead."""
    if "replies" in answers:
        return {r["question"]: r["choice"] for r in answers["replies"] if r["question"] in BANK}
    old = {"wants": ["wait", "think", "buy"], "month_end": ["left", "even", "short"], "surprise": ["savings", "cut", "borrow"]}
    return {k: v.index(answers[k]) for k, v in old.items() if answers.get(k) in v}


def _recent(db: Session, user: User, today: dt.date) -> list[tuple[Receipt, float]]:
    """The user's own receipts of the last complete months, without the household's, in their currency."""
    last, totals, rows = _back(today, 1), Totals(user), []
    for r in db.scalars(select(Receipt).where(
            Receipt.user_id == user.id, Receipt.deleted_at.is_(None),
            Receipt.date.between(dt.date.fromisoformat(_back(today, HISTORY) + "-01"), dt.date.fromisoformat(f"{last}-{_days(last)}")))):
        worth, rate = share(r), 1 if r.currency == totals.home else totals.rates.get(r.currency)
        if worth and worth > 0 and rate:
            rows.append((r, worth * rate))
    return rows


def _level(v: float, low: float, high: float) -> int:
    return 0 if v < low else 1 if v < high else 2


def observe(db: Session, user: User, today: dt.date | None = None) -> dict[str, int]:
    """What the user's spending says. Leaves out whatever there is too little data for."""
    today = today or dt.date.today()
    rows, seen = _recent(db, user, today), {}
    months, last = {f"{r.date:%Y-%m}" for r, _ in rows}, _back(today, 1)
    if len(rows) >= 10 and len(months) >= 2:
        income = sum(float(a) for a in db.scalars(select(Income.amount).where(Income.user_id == user.id, Income.month.is_(None))))
        used = sum(w for _, w in rows) / len(months) / income if income else 0
        if used >= 0.3:  # less than that more likely means that few receipts were added
            seen["spent"] = _level(used, 0.7, 0.95)
        free = [w for r, w in rows if r.category not in ("Rent", "Electricity", "Internet & phone", "Health")]
        if len(free) >= 8:
            usual = median(free)
            seen["big_buys"] = _level(sum(w for w in free if w > 4 * usual) / sum(free), 0.25, 0.55)
    by = defaultdict(float)
    for r, w in rows:
        if f"{r.date:%Y-%m}" == last:
            by[r.category] += w
    over = [by[b.category] > float(b.monthly_limit) for b in db.scalars(select(CategoryBudget).where(CategoryBudget.user_id == user.id)) if by[b.category]]
    if len(over) >= 2:
        seen["limits"] = _level(sum(over) / len(over), 0.01, 0.51)
    put = {f"{d:%Y-%m}" for d in db.scalars(select(GoalEntry.date).join(Goal).where(Goal.user_id == user.id, GoalEntry.amount > 0))}
    if len(put) >= 2:
        seen["saving"] = [2, 1, 1, 0][sum(_back(today, n) in put for n in range(1, 4))]
    return seen


def _facts(db: Session, user: User, income: float | None, today: dt.date) -> dict[str, str]:
    """What personal questions are filled in with. Shops and goals are text typed by people."""
    facts, rows = {}, _recent(db, user, today)
    if income:
        step = 10 ** max(0, math.floor(math.log10(income * 0.1)))
        facts["amount"] = money(user.currency, max(1, round(income * 0.1 / step)) * step, 0)
    by, visits = defaultdict(float), Counter()
    for r, w in rows:
        if r.category in ("Food", "Travel", "Shopping"):
            by[r.category] += w
            if r.vendor.strip():
                visits[r.vendor.strip()] += 1
    if len(rows) >= 5 and by:
        facts["category"] = max(by, key=by.get).lower()
    if visits and visits.most_common(1)[0][1] >= 3:
        facts["shop"] = visits.most_common(1)[0][0][:60]
    goals = db.scalars(select(Goal).where(Goal.user_id == user.id).order_by(Goal.id))
    goal = min((g for g in goals if sum(e.amount for e in g.entries) < g.target), key=lambda g: g.due or dt.date.max, default=None)
    if goal:
        facts["goal"] = goal.name
    return facts


def next_question(db: Session, user: User, work: str, income: float | None, replies: dict[str, int], today: dt.date | None = None) -> dict | None:
    """The question that tells the most now, or None when the model is sure enough."""
    today = today or dt.date.today()
    model = load(db)
    now = posterior(model, observe(db, user, today) | replies)
    if len(replies) >= MOST or (len(replies) >= LEAST and max(now) >= SURE):
        return None
    facts, row = _facts(db, user, income, today), db.get(YearPlan, user.id)
    before = replies_of(json.loads(row.answers)) if row and row.answers else {}

    def worth(k: str) -> float:  # a question about one's own life is nicer to answer, and one from last time is dull
        return gain(model, now, k) * (1.4 if BANK[k].work else 1.2 if BANK[k].needs else 1) * (0.6 if k in before else 1)

    best = max((k for k, q in BANK.items() if k not in replies and q.work in ("", work) and (not q.needs or q.needs in facts)), key=worth)
    q = BANK[best]
    return {"id": best, "text": q.text.format_map(facts), "options": list(q.options), "personal": q.personal}


def describe(db: Session, user: User, answers: dict, today: dt.date | None = None) -> dict:
    """The user's kind as it is now. It moves on when their spending does."""
    seen, replies = observe(db, user, today), replies_of(answers)
    mix = posterior(load(db), seen | replies)
    return {"kind": KINDS[mix.index(max(mix))], "mix": dict(zip(KINDS, mix)), "answers": len(replies), "seen": [SEEN[k][0][v] for k, v in seen.items()]}


# ---------- learning ----------
def learn(db: Session) -> int:
    """Fit the model to what everyone answered and how they spent. Returns how many people that were."""
    people = []
    for text in db.scalars(select(YearPlan.answers).where(YearPlan.answers.is_not(None)).order_by(YearPlan.user_id.desc()).limit(MAX_PEOPLE)):
        a = json.loads(text)
        people.append({k: v for k, v in a.get("seen", {}).items() if k in SEEN} | replies_of(a))
    if len(people) >= MIN_PEOPLE:
        db.merge(LearnedModel(name=NAME, params=json.dumps(fit(people)), people=len(people), learned_at=utcnow()))
        db.commit()
    return len(people)


def learn_if_due(db: Session) -> None:
    """At most once a day, after someone took the quiz. Never lets that fail."""
    try:
        row = db.get(LearnedModel, NAME)
        if not row or row.learned_at < utcnow() - dt.timedelta(days=1):
            learn(db)
    except Exception:
        db.rollback()
        log.exception("Learning from the quiz failed")
