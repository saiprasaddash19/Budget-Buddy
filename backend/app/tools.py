"""What the AI can do with a user's data. Shared by Buddy, the chatbot on the site
(assistant.py), and the MCP server for AI apps on your computer (mcp_server.py).

Every call is checked against its pydantic model and runs as one signed-in user, through
the same household scoping as the API. Tools with a `confirm` describe what they are about
to do, and the caller must get the user's agreement before running them.
"""

import calendar
import datetime as dt
import json
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from operator import eq, ge, le
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import bills as bills_api, goals as goals_api, month as month_api, receipts as receipts_api, year as year_api
from .db import Bill, Budget, CategoryBudget, Goal, Receipt, User, YearPlan, shared_ids, utcnow
from .extract import CATEGORIES, PAYMENTS
from .money import Totals, money, share
from .receipts import Amount, Category, Currency, Item, Limit, Month, Payment, ReceiptIn, Split, Unsure, check_splits, json_list, receipt_out

MANY = 5  # changing more receipts than this at once needs the user's agreement
Ids = Annotated[list[int], Field(min_length=1, max_length=500)]


class ToolError(Exception):
    """Something the AI should know about and can correct."""


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class Context:
    db: Session
    user: User
    read_file: Callable[[int | str], tuple[str, bytes]]  # returns the media type and the contents


@dataclass
class Tool:
    name: str
    description: str
    args: type[Args]
    run: Callable[[Context, Args], tuple[dict, str | None]]  # the result, and what to tell the user it did
    confirm: Callable[[Context, Args], str | None] | None = None
    doing: str = "Looking through your data"

    @property
    def read_only(self) -> bool:
        return self.name in READS

    def schema(self) -> dict:
        return self.args.model_json_schema()


READS = {"search_receipts", "summarize_spending", "get_bills_budgets_goals", "get_month_plan", "get_year_plan", "get_quiz_question", "can_i_buy"}


def parse(tool: Tool, raw) -> Args:
    try:
        return tool.args.model_validate(raw)
    except ValidationError as e:
        raise ToolError("; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:8]))


def call(tool: Tool, ctx: Context, args: Args) -> tuple[dict, str | None]:
    try:
        return tool.run(ctx, args)
    except HTTPException as e:
        ctx.db.rollback()
        raise ToolError(str(e.detail))


def as_text(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, default=str)


def _mine(ctx: Context, trashed: bool = False):
    q = select(Receipt).where(Receipt.user_id.in_(shared_ids(ctx.user)))
    return q.where(Receipt.deleted_at.is_not(None) if trashed else Receipt.deleted_at.is_(None))


def _pick(ctx: Context, ids: list[int], trashed: bool = False) -> list[Receipt]:
    """All the receipts asked for, or an error, so a wrong id never goes unnoticed."""
    rows = ctx.db.scalars(_mine(ctx, trashed).where(Receipt.id.in_(ids))).all()
    missing = set(ids) - {r.id for r in rows}
    if missing:
        raise ToolError(f"No such receipt{' in the trash' if trashed else ''}: {', '.join(map(str, sorted(missing)))}. Nothing was changed.")
    return rows


def _name(r: Receipt) -> str:
    return f"{r.vendor or 'Unnamed'} {money(r.currency, r.total)}" + (f" ({r.date})" if r.date else "")


def _names(rows: list[Receipt]) -> str:
    return ", ".join(_name(r) for r in rows[:8]) + (f" and {len(rows) - 8} more" if len(rows) > 8 else "")


def _n(count: int, word: str = "receipt") -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _brief(r: Receipt) -> dict:
    d = receipt_out(r)
    d["has_photo"] = bool(d.pop("image"))
    d["confidence"] = round(d["confidence"], 2)
    for k in ("user_id", "pdf"):
        del d[k]
    return d


# ---------- reading ----------
class Search(Args):
    text: str = Field("", max_length=100, description="Found in the vendor, note, tags or item names")
    date_from: dt.date | None = None
    date_to: dt.date | None = None
    category: Category | None = None
    payment: Payment | None = Field(None, description="An empty string finds receipts without a payment method")
    tag: str = Field("", max_length=30)
    min_total: Amount | None = None
    max_total: Amount | None = None
    needs_review: bool | None = Field(None, description="true for receipts the user should still check")
    in_trash: bool = False
    sort: Literal["newest_added", "latest_date", "highest_total", "lowest_total"] = "latest_date"
    limit: int = Field(20, ge=1, le=100)


def _needs_review(r: Receipt) -> bool:
    return not r.reviewed and (r.confidence < 0.7 or bool(r.unsure) or not r.date or not r.vendor or r.total is None)


def search(ctx: Context, a: Search):
    q = _mine(ctx, a.in_trash)
    if a.text:
        q = q.where(or_(*(c.icontains(a.text, autoescape=True) for c in (Receipt.vendor, Receipt.note, Receipt.tags, Receipt.items))))
    for value, column, test in (
        (a.date_from, Receipt.date, ge), (a.date_to, Receipt.date, le), (a.category, Receipt.category, eq),
        (a.payment, Receipt.payment, eq), (a.min_total, Receipt.total, ge), (a.max_total, Receipt.total, le),
    ):
        if value is not None:
            q = q.where(test(column, value))
    rows = [r for r in ctx.db.scalars(q)
            if (not a.tag or a.tag.lower() in r.tags.lower().split(",")) and (a.needs_review is None or _needs_review(r) == a.needs_review)]
    rows.sort(key=lambda r: r.id, reverse=True)
    if a.sort == "latest_date":
        rows.sort(key=lambda r: r.date or dt.date.min, reverse=True)
    elif a.sort != "newest_added":
        high = a.sort == "highest_total"
        rows = sorted((r for r in rows if r.total is not None), key=lambda r: r.total, reverse=high) + [r for r in rows if r.total is None]
    t = Totals(ctx.user)
    for r in rows:
        t.add(r.currency, share(r))
    return {"found": t.out(), "showing": min(a.limit, len(rows)), "receipts": [_brief(r) for r in rows[:a.limit]]}, None


class Summary(Args):
    date_from: dt.date | None = None
    date_to: dt.date | None = None
    group_by: Literal["category", "payment", "vendor", "month", "item", "added_by"] = "category"


def summarize(ctx: Context, a: Summary):
    q = _mine(ctx)
    if a.date_from:
        q = q.where(Receipt.date >= a.date_from)
    if a.date_to:
        q = q.where(Receipt.date <= a.date_to)
    names = dict(ctx.db.execute(select(User.id, User.name).where(User.id.in_(shared_ids(ctx.user)))).all())
    everything, tax, groups = Totals(ctx.user), Totals(ctx.user), defaultdict(lambda: Totals(ctx.user))
    for r in ctx.db.scalars(q):
        everything.add(r.currency, share(r))
        tax.add(r.currency, r.tax)
        if a.group_by == "item":
            for i in json.loads(r.items) if r.items else []:
                groups[i["name"].strip().capitalize()].add(r.currency, i["amount"])
        else:
            key = {"category": r.category, "payment": r.payment or "Not shown", "vendor": r.vendor or "Unnamed",
                   "month": f"{r.date:%Y-%m}" if r.date else "No date", "added_by": names.get(r.user_id)}[a.group_by]
            groups[key].add(r.currency, share(r))
    order = sorted(groups.items(), key=(lambda x: x[0]) if a.group_by == "month" else (lambda x: -x[1].total))
    return {"all": everything.out(), "tax": tax.out()["total"], "groups": [{"name": k, **v.out()} for k, v in order[:60]]}, None


class Nothing(Args):
    pass


def _bill(b: Bill, today: dt.date) -> dict:
    last = calendar.monthrange(today.year, today.month)[1]
    d = bills_api._out(b)
    paid = d.pop("paid_month") == f"{today:%Y-%m}"
    return {**d, "paid_this_month": paid, "days_until_due": None if paid else min(b.due_day, last) - today.day}


def overview(ctx: Context, _: Nothing):
    today, me = dt.date.today(), ctx.user
    start = today.replace(day=1)
    end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    month = ctx.db.scalars(_mine(ctx).where(Receipt.date.between(start, end))).all()
    budgets, taken = [], receipts_api.carried(ctx.db, me, today)
    for table, key in ((Budget, "payment"), (CategoryBudget, "category")):
        for b in ctx.db.scalars(select(table).where(table.user_id == me.id)):
            t = Totals(me)
            for r in month:
                if getattr(r, key) == getattr(b, key):
                    t.add(r.currency, share(r))
            off = taken[key].get(getattr(b, key), 0)
            limit = float(b.monthly_limit) - off
            budgets.append({"kind": key, "name": getattr(b, key), "monthly_limit": limit, "taken_off_for_last_month": off, "spent": t.out(), "left": round(limit - t.total, 2)})
    bills = ctx.db.scalars(select(Bill).where(Bill.user_id.in_(shared_ids(me))).order_by(Bill.due_day)).all()
    goals = ctx.db.scalars(select(Goal).where(Goal.user_id == me.id).order_by(Goal.id)).all()
    return {
        "today": today, "currency": me.currency, "exchange_rates": json.loads(me.rates) if me.rates else {},
        "bills": [_bill(b, today) for b in bills], "budgets": budgets,
        "goals": [{**(g := goals_api.goal_out(x)), "entries": g["entries"][:10]} for x in goals],
    }, None


# ---------- receipts ----------
KEEP = "Last day of the warranty, or of the time to return it. Only when printed or said by the user"
SPLITS = "What each other person owes the user for this bill, without the user's own part. Only when the user asks to split it"


class NewReceipt(Args):
    date: dt.date | None = None
    vendor: str = Field("", max_length=200)
    total: Amount | None = Field(None, description="The final amount paid, tax included")
    tax: Amount | None = None
    currency: Currency | None = Field(None, description="A symbol such as ₹ or $. Leave out for the user's own currency")
    category: Category = "Other"
    payment: Payment = Field("", description="Empty when not shown")
    items: list[Item] = Field([], max_length=200, description="Each printed line, without subtotals and taxes")
    note: str = Field("", max_length=1000)
    tags: list[Annotated[str, Field(max_length=30)]] = Field([], max_length=10)
    unsure: list[Unsure] = Field([], max_length=5, description="Fields that were hard to read or ambiguous, so the user is shown what to check")
    keep_until: dt.date | None = Field(None, description=KEEP)
    splits: list[Split] = Field([], max_length=receipts_api.MAX_SPLITS, description=SPLITS)
    confidence: float = Field(ge=0, le=1, description="How sure you are of the reading. Below 0.7 asks the user to check it")


class ChatReceipt(NewReceipt):
    file: int | None = Field(None, description="Number of the file it was read from, so the photo is kept with it")


class LocalReceipt(NewReceipt):
    file: str | None = Field(None, max_length=1000, description="Full path of the photo or PDF it was read from, so it is kept with the receipt")


class AddChat(Args):
    receipts: list[ChatReceipt] = Field(min_length=1, max_length=50)


class AddLocal(Args):
    receipts: list[LocalReceipt] = Field(min_length=1, max_length=50)


def add(ctx: Context, a: AddChat | AddLocal):
    made, out = [], []
    for x in a.receipts:
        try:
            body = ReceiptIn(**x.model_dump(exclude={"file", "currency"}), currency=x.currency or ctx.user.currency)
        except ValidationError as e:
            ctx.db.rollback()
            raise ToolError(f"Nothing was added. {x.vendor or 'A receipt'}: {e.errors()[0]['msg']}.")
        r = Receipt(user_id=ctx.user.id, **body.columns())
        if x.file is not None:
            r.image_type, r.image = ctx.read_file(x.file)
        same = r.vendor and r.date and r.total is not None and ctx.db.scalar(_mine(ctx).where(
            func.lower(Receipt.vendor) == r.vendor.lower(), Receipt.date == r.date, Receipt.total == round(body.total, 2)).limit(1))
        ctx.db.add(r)
        ctx.db.flush()
        made.append(r)
        out.append({"id": r.id, "vendor": r.vendor, "needs_review": _needs_review(r), **({"possible_duplicate_of": same.id} if same else {})})
    ctx.db.commit()
    return {"saved": out}, f"Saved {_names(made)}"


class Change(Args):
    ids: Ids
    date: dt.date | None = None
    vendor: str | None = Field(None, max_length=200)
    total: Amount | None = None
    tax: Amount | None = None
    currency: Currency | None = None
    category: Category | None = None
    payment: Payment | None = None
    note: str | None = Field(None, max_length=1000, description="Replaces the old note")
    items: list[Item] | None = Field(None, max_length=200, description="Replaces all the old items")
    keep_until: dt.date | None = Field(None, description=KEEP)
    splits: list[Split] | None = Field(None, max_length=receipts_api.MAX_SPLITS, description=SPLITS + ". Replaces the old list; an empty list ends the split")
    reviewed: bool | None = Field(None, description="true when the user says the details are right")
    add_tags: list[Annotated[str, Field(min_length=1, max_length=30, pattern="^[^,]+$")]] = Field([], max_length=10)
    remove_tags: list[str] = Field([], max_length=10)

    @model_validator(mode="after")
    def something(self):
        if not self.model_fields_set - {"ids"}:
            raise ValueError("say what to change")
        return self

    def values(self) -> dict:
        return {k: v for k, v in self.model_dump(exclude={"ids", "items", "splits", "add_tags", "remove_tags"}).items() if v is not None}


def change(ctx: Context, a: Change):
    rows = _pick(ctx, a.ids)
    for r in rows:
        for k, v in a.values().items():
            setattr(r, k, v)
        r.unsure = "" if r.reviewed else ",".join(x for x in r.unsure.split(",") if x and x not in a.values())
        if a.items is not None:
            r.items = json_list(a.items)
        if a.splits is not None:
            r.splits = json_list(a.splits)
        try:
            check_splits(None if r.total is None else float(r.total), [Split(**s) for s in json.loads(r.splits)] if r.splits else [])
        except ValueError as e:
            ctx.db.rollback()
            raise ToolError(f"Nothing was changed: {e}.")
        tags = {t.lower(): t for t in (r.tags.split(",") if r.tags else [])}
        for t in a.remove_tags:
            tags.pop(t.strip().lower(), None)
        for t in a.add_tags:
            tags.setdefault(t.strip().lower(), t.strip())
        if len(tags) > receipts_api.MAX_TAGS:
            ctx.db.rollback()
            raise ToolError(f"A receipt can have {receipts_api.MAX_TAGS} tags at most. Nothing was changed.")
        r.tags = ",".join(tags.values())
    ctx.db.commit()
    return {"updated": [_brief(r) for r in rows[:20]]}, f"Updated {_names(rows)}"


def confirm_change(ctx: Context, a: Change) -> str | None:
    rows = _pick(ctx, a.ids)
    if len(rows) <= MANY:
        return None
    what = [f"{k} to {v if v != '' else 'nothing'}" for k, v in a.values().items()]
    what += [f"tag {t}" for t in a.add_tags] + [f"without tag {t}" for t in a.remove_tags] + (["new items"] if a.items is not None else []) + (["a new split"] if a.splits is not None else [])
    return f"Change {_n(len(rows))} ({'; '.join(what)}): {_names(rows)}"


class Which(Args):
    ids: Ids


def trash(ctx: Context, a: Which):
    rows = _pick(ctx, a.ids)
    for r in rows:
        r.deleted_at = utcnow()
    ctx.db.commit()
    return {"moved_to_trash": [r.id for r in rows], "kept_for_days": receipts_api.TRASH_DAYS}, f"Moved to the trash: {_names(rows)}"


def restore(ctx: Context, a: Which):
    rows = _pick(ctx, a.ids, trashed=True)
    for r in rows:
        r.deleted_at = None
    ctx.db.commit()
    return {"restored": [r.id for r in rows]}, f"Restored {_names(rows)}"


class PaidBack(Args):
    name: str = Field(min_length=1, max_length=60)
    currency: Currency | None = Field(None, description="Leave out for the user's own currency")


def paid_back(ctx: Context, a: PaidBack):
    rows = receipts_api.settle_with(ctx.db, ctx.user, a.name, a.currency or ctx.user.currency)
    if not rows:
        raise ToolError(f"{a.name} doesn't owe the user anything in that currency. get_month_plan lists who does.")
    return {"settled_receipts": [r.id for r in rows]}, f"Marked what {a.name} owed you as paid back"


# ---------- bills ----------
class SaveBill(Args):
    id: int | None = Field(None, description="Leave out to add a new bill")
    name: str = Field(min_length=1, max_length=200)
    amount: Limit | None = Field(None, description="Leave out when it varies from month to month")
    category: Category = "Other"
    payment: Payment = ""
    due_day: int = Field(ge=1, le=31)


def save_bill(ctx: Context, a: SaveBill):
    body = bills_api.BillNew(**a.model_dump(exclude={"id"}))
    b = bills_api.update_bill(a.id, bills_api.BillIn(**a.model_dump(exclude={"id"})), ctx.user, ctx.db) if a.id else bills_api.add_bill(body, ctx.user, ctx.db)
    return {"bill": b}, f"{'Updated' if a.id else 'Added'} the bill {b['name']}, due on day {b['due_day']}"


class PayBill(Args):
    bill_id: int
    receipt_id: int | None = Field(None, description="A saved receipt for this payment, so that it isn't recorded twice")
    amount: Amount | None = Field(None, description="Only without receipt_id. Leave out to use the bill's usual amount")
    date: dt.date | None = Field(None, description="Only without receipt_id. Today if left out")
    payment: Payment | None = None


def pay_bill(ctx: Context, a: PayBill):
    today = dt.date.today()
    month = f"{today:%Y-%m}"
    b = bills_api._own(ctx.db, ctx.user, a.bill_id, lock=True)
    if b.paid_for == month:
        raise ToolError("This bill is already marked as paid this month.")
    if a.receipt_id:
        [r] = _pick(ctx, [a.receipt_id])
    else:
        amount = a.amount if a.amount is not None else b.amount
        if amount is None:
            raise ToolError("This bill's amount varies, so ask the user how much was paid.")
        r = Receipt(user_id=ctx.user.id, date=a.date or today, vendor=b.name, total=amount, currency=ctx.user.currency, category=b.category,
                    payment=b.payment if a.payment is None else a.payment, confidence=1, reviewed=True)
        ctx.db.add(r)
    b.paid_month, b.receipt = month, r
    ctx.db.commit()
    return {"bill": _bill(b, today), "receipt_id": r.id}, f"Marked {b.name} as paid, {money(r.currency, r.total)}"


class OneBill(Args):
    bill_id: int


def delete_bill(ctx: Context, a: OneBill):
    name = bills_api._own(ctx.db, ctx.user, a.bill_id).name
    bills_api.delete_bill(a.bill_id, ctx.user, ctx.db)
    return {"deleted": a.bill_id}, f"Deleted the bill {name}"


def confirm_delete_bill(ctx: Context, a: OneBill) -> str:
    return f"Delete the monthly bill {bills_api._own(ctx.db, ctx.user, a.bill_id).name}. Its receipts are kept"


# ---------- budgets and goals ----------
class SetBudget(Args):
    kind: Literal["category", "payment"]
    name: str = Field(description=f"A category ({', '.join(CATEGORIES)}) or a payment method ({', '.join(PAYMENTS)})")
    monthly_limit: Limit | None = Field(description="null removes the limit")

    @model_validator(mode="after")
    def known(self):
        if self.name not in (CATEGORIES if self.kind == "category" else PAYMENTS):
            raise ValueError(f"unknown {self.kind}")
        return self


def set_budget(ctx: Context, a: SetBudget):
    table = CategoryBudget if a.kind == "category" else Budget
    ctx.db.refresh(ctx.user, with_for_update=True)  # the same lock as put_budget
    row = ctx.db.get(table, (ctx.user.id, a.name))
    if a.monthly_limit is None:
        if row:
            ctx.db.delete(row)
    elif row:
        row.monthly_limit, row.alert_month, row.alert_level = a.monthly_limit, None, None
    else:
        ctx.db.add(table(user_id=ctx.user.id, monthly_limit=a.monthly_limit, since=f"{dt.date.today():%Y-%m}", **{a.kind: a.name}))
    ctx.db.commit()
    done = f"Removed the {a.name} budget" if a.monthly_limit is None else f"Set the {a.name} budget to {money(ctx.user.currency, a.monthly_limit)} a month"
    return {"ok": True}, done


class SaveGoal(Args):
    id: int | None = Field(None, description="Leave out to start a new goal")
    name: str = Field(min_length=1, max_length=100)
    target: Limit
    due: dt.date | None = Field(None, description="When the user wants to have the money")
    kind: goals_api.Kind | None = Field(None, description="What sort of goal it is. Worked out from the name when left out")


def save_goal(ctx: Context, a: SaveGoal):
    body = goals_api.GoalIn(**a.model_dump(exclude={"id"}))
    g = goals_api.update_goal(a.id, body, ctx.user, ctx.db) if a.id else goals_api.add_goal(body, ctx.user, ctx.db)
    return {"goal": g}, f"{'Updated' if a.id else 'Started'} the goal {g['name']}, {money(ctx.user.currency, g['target'])}"


class GoalMoney(Args):
    goal_id: int
    amount: Amount = Field(description="Negative when money is taken out")
    date: dt.date | None = Field(None, description="Today if left out")


def goal_money(ctx: Context, a: GoalMoney):
    try:
        body = goals_api.EntryIn(amount=a.amount, date=a.date or dt.date.today())
    except ValidationError:
        raise ToolError("The amount cannot be zero.")
    g = goals_api.add_entry(a.goal_id, body, ctx.user, ctx.db)
    moved = money(ctx.user.currency, abs(a.amount))
    return {"goal": g}, f"Put {moved} towards {g['name']}" if a.amount > 0 else f"Took {moved} out of {g['name']}"


class OneGoal(Args):
    goal_id: int


def delete_goal(ctx: Context, a: OneGoal):
    name = goals_api.own_goal(ctx.db, ctx.user, a.goal_id).name
    goals_api.delete_goal(a.goal_id, ctx.user, ctx.db)
    return {"deleted": a.goal_id}, f"Deleted the goal {name}"


def confirm_delete_goal(ctx: Context, a: OneGoal) -> str:
    return f"Delete the savings goal {goals_api.own_goal(ctx.db, ctx.user, a.goal_id).name} and its history"


# ---------- this month ----------
def month_plan(ctx: Context, _: Nothing):
    return month_api.plan(ctx.db, ctx.user), None


class SaveIncome(Args):
    id: int | None = Field(None, description="Leave out to add a new one")
    name: str = Field(min_length=1, max_length=100, description="Such as Salary")
    amount: Limit
    month: Month | None = Field(None, description="YYYY-MM for money that comes once. Leave out when it comes every month")


def save_income(ctx: Context, a: SaveIncome):
    body = month_api.IncomeIn(**a.model_dump(exclude={"id"}))
    i = month_api.update_income(a.id, body, ctx.user, ctx.db) if a.id else month_api.add_income(body, ctx.user, ctx.db)
    return {"income": i}, f"{'Updated' if a.id else 'Added'} the income {i['name']}, {money(ctx.user.currency, i['amount'])}{'' if i['month'] else ' a month'}"


class OneIncome(Args):
    income_id: int


def delete_income(ctx: Context, a: OneIncome):
    name = month_api.own_income(ctx.db, ctx.user, a.income_id).name
    month_api.delete_income(a.income_id, ctx.user, ctx.db)
    return {"deleted": a.income_id}, f"Deleted the income {name}"


def confirm_delete_income(ctx: Context, a: OneIncome) -> str:
    return f"Delete the income {month_api.own_income(ctx.db, ctx.user, a.income_id).name}"


# ---------- the year ----------
def year_plan(ctx: Context, _: Nothing):
    return year_api.year_out(ctx.db, ctx.user), None


class CanIBuy(Args, year_api.Afford):
    pass


def can_i_buy(ctx: Context, a: CanIBuy):
    return year_api.afford(ctx.db, ctx.user, a), None


class QuizQuestion(Args, year_api.Ask):
    pass


def quiz_question(ctx: Context, a: QuizQuestion):
    return year_api.ask(ctx.db, ctx.user, a), None


class MakeYear(Args, year_api.QuizIn):
    pass


def make_year(ctx: Context, a: MakeYear):
    y = year_api.save_quiz(ctx.db, ctx.user, a)
    return y, f"Planned your year, with {money(ctx.user.currency, y['saved_in_total'])} saved at the end"


def confirm_make_year(ctx: Context, _: MakeYear) -> str | None:
    row = ctx.db.get(YearPlan, ctx.user.id)
    return "Replace your year plan with a new one" if row and row.answers else None


class YearMonth(Args, year_api.MonthBudget):
    pass


def set_year_month(ctx: Context, a: YearMonth):
    y = year_api.set_month(ctx.db, ctx.user, a.month, a.budget)
    return y, f"Set the budget for {a.month} to {money(ctx.user.currency, a.budget)}"


ADD = "Save one or more receipts or bills that were paid. Use this for every receipt read from a photo or PDF, and for spending the user describes. One photo can hold several receipts."

COMMON = [
    Tool("search_receipts", "Find saved receipts and their total. Also gives the ids that other tools need.", Search, search),
    Tool("summarize_spending", "Total spending between two dates, split by category, payment method, vendor, month, single item or the person who added it. Use this for totals instead of adding up receipts yourself.", Summary, summarize, doing="Adding up your spending"),
    Tool("get_bills_budgets_goals", "The user's monthly bills with what is due, budgets with what is left this month (less what going over last month took off), savings goals, currency and exchange rates.", Nothing, overview, doing="Checking your bills and budgets"),
    Tool("get_month_plan", "This month at a glance: income, money spent, bills still to pay, money left and what that is per day, a forecast for the end of the month, budgets heading over their limit, payments that look like monthly bills, suggested budgets from past months, what stands out such as price rises, who still owes the user money for split bills, and warranties that end soon. Use this for questions about affording something, saving more or making a budget.", Nothing, month_plan, doing="Working out your month"),
    Tool("get_year_plan", "The user's year plan: their quiz answers and money personality, a budget for each of 12 months with bigger ones for vacations, what was spent, what is saved by then, and when each savings goal is reached. answers is null when the user has no plan yet.", Nothing, year_plan, doing="Looking at your year"),
    Tool("can_i_buy", "Whether a salary is enough to save for something such as a car in a number of months: what to save each month, whether that is realistic with the bills and other goals, how long it would take, and the highest price that fits. Changes nothing.", CanIBuy, can_i_buy, doing="Working out if you can buy it"),
    Tool("get_quiz_question", "The next quiz question about the user's habits, chosen by a model from the answers so far. question is null when nothing more needs to be asked.", QuizQuestion, quiz_question, doing="Choosing a question"),
    Tool("make_year_plan", "Work out a new 12-month plan from the quiz answers. It replaces the old plan and its changed months. To change one answer, take the others from get_year_plan.", MakeYear, make_year, confirm_make_year, "Planning your year"),
    Tool("set_year_month", "Change the total budget of one month in the year plan.", YearMonth, set_year_month, doing="Changing the year plan"),
    Tool("save_income", "Add or change money coming in, such as a salary. Changing one replaces all its fields.", SaveIncome, save_income, doing="Saving your income"),
    Tool("delete_income", "Delete an income.", OneIncome, delete_income, confirm_delete_income, "Deleting the income"),
    Tool("update_receipts", "Change details of saved receipts. Only the fields given are changed, the same way on every id.", Change, change, confirm_change, "Updating receipts"),
    Tool("delete_receipts", "Move receipts to the trash, where they stay for 30 days.", Which, trash, lambda c, a: f"Move {_n(len(set(a.ids)))} to the trash: {_names(_pick(c, a.ids))}", "Deleting receipts"),
    Tool("restore_receipts", "Bring receipts back from the trash.", Which, restore, doing="Restoring receipts"),
    Tool("mark_paid_back", "Record that a person has paid back everything they owed the user for split bills.", PaidBack, paid_back, doing="Updating who owes you"),
    Tool("save_bill", "Add or change a bill that comes every month, such as rent. Changing one replaces all its fields.", SaveBill, save_bill, doing="Saving the bill"),
    Tool("record_bill_payment", "Mark a monthly bill as paid for this month. Give receipt_id if its receipt is already saved; otherwise a receipt is made.", PayBill, pay_bill, doing="Recording the payment"),
    Tool("delete_bill", "Delete a monthly bill.", OneBill, delete_bill, confirm_delete_bill, "Deleting the bill"),
    Tool("set_budget", "Set or remove a monthly spending limit.", SetBudget, set_budget, doing="Setting the budget"),
    Tool("save_goal", "Start or change a savings goal. Changing one replaces all its fields.", SaveGoal, save_goal, doing="Saving the goal"),
    Tool("add_to_goal", "Record money put towards a savings goal, or taken out of it.", GoalMoney, goal_money, doing="Updating the goal"),
    Tool("delete_goal", "Delete a savings goal and its history.", OneGoal, delete_goal, confirm_delete_goal, "Deleting the goal"),
]
CHAT = {t.name: t for t in [Tool("add_receipts", ADD, AddChat, add, doing="Saving receipts"), *COMMON]}
LOCAL = {t.name: t for t in [Tool("add_receipts", ADD, AddLocal, add, doing="Saving receipts"), *COMMON]}
