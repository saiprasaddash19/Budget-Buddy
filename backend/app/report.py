"""Detailed PDF reports of a month and of a year, downloaded from the Summary page.

fpdf2 draws them without a browser. It is imported only when a report is asked for, so nothing else
waits for it. The font (fonts/, with its licence) has the ₹ sign, which the fonts built into PDF lack.
Characters it doesn't have, such as Hindi letters or emoji, become a question mark."""

import calendar
import datetime as dt
import json
from collections import defaultdict
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .auth import CurrentUser, Db
from .db import Bill, Goal, GoalEntry, Income, Investment, Receipt, User, shared_ids, today_for
from .money import Totals, money, share
from .receipts import Month, budget_use
from .summary import bounds, previous, receipts_between
from .year import year_out

FONTS = Path(__file__).parent / "fonts"
MOST_ROWS = 1000  # receipts listed one by one; the totals always count all of them
INK, MUTE, LINE, BLUE, SOFT, RED = (20, 32, 30), (76, 90, 86), (198, 208, 203), (43, 63, 208), (238, 242, 239), (176, 32, 26)
WIDTH = 180  # mm between the margins of an A4 page

router = APIRouter(prefix="/api/report")


def _paper(title: str, sub: str):
    from fpdf import FPDF

    class Paper(FPDF):
        def footer(self):
            self.set_y(-12)
            self.set_font("d", size=7)
            self.set_text_color(*MUTE)
            self.cell(0, 5, f"{title}  ·  page {self.page_no()} of {{nb}}", align="C")

        def text_of(self, v) -> str:
            """One line that the font can show. Shop names come from receipts and can hold anything."""
            known = self.fonts["d"].cmap
            text = " ".join("".join(ch if ch.isprintable() else " " for ch in str(v)).split())
            return "".join(ch if ord(ch) in known else "?" for ch in text)

        def fit(self, v, width: float) -> str:
            t = self.text_of(v)
            if self.get_string_width(t) <= width:
                return t
            while t and self.get_string_width(t + "…") > width:
                t = t[:-1]
            return t + "…"

        def room(self, height: float) -> None:
            if self.get_y() + height > self.page_break_trigger:
                self.add_page()

        def head(self, text: str, need: float = 24) -> None:
            self.room(need)
            self.ln(5)
            self.set_font("d", "B", 11.5)
            self.set_text_color(*INK)
            self.cell(0, 7, self.text_of(text), new_x="LMARGIN", new_y="NEXT")

        def note(self, text: str) -> None:
            self.set_font("d", size=8.5)
            self.set_text_color(*MUTE)
            self.multi_cell(0, 4.6, self.text_of(text), new_x="LMARGIN", new_y="NEXT")

        def table(self, heads: list[tuple[str, float, str]], rows: list[list], strong: int | None = None) -> None:
            """heads: (title, width in mm, "L" or "R"). The heading is repeated on every page. strong: a row in bold."""
            def top():
                self.set_font("d", "B", 8)
                self.set_text_color(*MUTE)
                for t, w, a in heads:
                    self.cell(w, 6, self.fit(t, w - 2), border="B", align=a)
                self.ln()

            self.set_draw_color(*LINE)
            top()
            for n, row in enumerate(rows):
                if self.get_y() + 5.6 > self.page_break_trigger:
                    self.add_page()
                    top()
                self.set_font("d", "B" if n == strong else "", 8)
                self.set_text_color(*INK)
                for v, (_, w, a) in zip(row, heads):
                    self.cell(w, 5.6, self.fit(v, w - 2), border="B", align=a)
                self.ln()

        def bars(self, rows: list[tuple[str, float]], cur: str, whole: float) -> None:
            top = max((v for _, v in rows), default=0) or 1
            for name, v in rows:
                self.room(6)
                y = self.get_y()
                self.set_font("d", size=8.5)
                self.set_text_color(*INK)
                self.cell(46, 6, self.fit(name, 44))
                self.set_fill_color(*SOFT)
                self.rect(self.l_margin + 46, y + 1.3, 80, 3.4, "F")
                self.set_fill_color(*BLUE)
                if v > 0:
                    self.rect(self.l_margin + 46, y + 1.3, 80 * v / top, 3.4, "F")
                self.set_x(self.l_margin + 128)
                self.cell(38, 6, money(cur, v), align="R")
                self.cell(14, 6, f"{v / whole * 100:.0f}%" if whole > 0 else "", align="R", new_x="LMARGIN", new_y="NEXT")

        def columns(self, values: list[float], labels: list[str], limits: list[float | None] | None = None) -> None:
            """A column for each day or month, with a red line where the budget was."""
            self.room(42)
            limits = limits or [None] * len(values)
            top, y, w = max([*values, *(x or 0 for x in limits)], default=0) or 1, self.get_y() + 2, WIDTH / len(values)
            for n, (v, label, limit) in enumerate(zip(values, labels, limits)):
                x = self.l_margin + n * w
                h = 32 * max(0.0, v) / top
                self.set_fill_color(*BLUE)
                if h > 0:
                    self.rect(x + w * 0.15, y + 32 - h, w * 0.7, h, "F")
                if limit:
                    self.set_draw_color(*RED)
                    self.line(x + w * 0.05, y + 32 - 32 * limit / top, x + w * 0.95, y + 32 - 32 * limit / top)
                self.set_xy(x, y + 32.5)
                self.set_font("d", size=6.5)
                self.set_text_color(*MUTE)
                self.cell(w, 4, label, align="C")
            self.set_draw_color(*LINE)
            self.line(self.l_margin, y + 32, self.l_margin + WIDTH, y + 32)
            self.set_xy(self.l_margin, y + 38)

        def figures(self, boxes: list[tuple[str, str]]) -> None:
            for start in range(0, len(boxes), 4):
                y, w = self.get_y(), WIDTH / 4
                for n, (label, v) in enumerate(boxes[start:start + 4]):
                    x = self.l_margin + n * w
                    self.set_fill_color(*SOFT)
                    self.rect(x, y, w - 2, 15, "F")
                    self.set_xy(x + 2, y + 2)
                    self.set_font("d", size=7.5)
                    self.set_text_color(*MUTE)
                    self.cell(w - 6, 4, self.fit(label, w - 6))
                    self.set_xy(x + 2, y + 7)
                    self.set_font("d", "B", 10)
                    self.set_text_color(*INK)
                    self.cell(w - 6, 6, self.fit(v, w - 6))
                self.set_xy(self.l_margin, y + 17)

    pdf = Paper(format="A4")
    pdf.set_margin(15)
    pdf.set_auto_page_break(True, 16)
    pdf.add_font("d", "", FONTS / "DejaVuSans.ttf")
    pdf.add_font("d", "B", FONTS / "DejaVuSans-Bold.ttf")
    pdf.set_title(title)
    pdf.add_page()
    pdf.set_font("d", "B", 18)
    pdf.set_text_color(*BLUE)
    pdf.cell(0, 10, pdf.text_of(title), new_x="LMARGIN", new_y="NEXT")
    pdf.note(sub)
    pdf.ln(3)
    return pdf


class Money:
    """Adds up receipts in the user's currency. Those without an exchange rate are named, never guessed."""

    def __init__(self, user: User):
        self.user, self.cur, self.rates = user, user.currency, user.rate_map

    def rate(self, r: Receipt) -> float:
        return 1 if r.currency == self.cur else self.rates.get(r.currency) or 0

    def worth(self, r: Receipt) -> float:
        return float(share(r) or 0) * self.rate(r)

    def total(self, rows: list[Receipt]) -> Totals:
        t = Totals(self.user)
        for r in rows:
            t.add(r.currency, share(r))
        return t

    def by(self, rows: list[Receipt], key) -> list[tuple[str, float]]:
        out = defaultdict(float)
        names = {}
        for r in rows:
            k = key(r)
            out[names.setdefault(k.strip().lower(), k.strip())] += self.worth(r)
        return sorted(((k, v) for k, v in out.items() if v > 0), key=lambda x: -x[1])

    def items(self, rows: list[Receipt]) -> list[tuple[str, float]]:
        out, names = defaultdict(float), {}
        for r in rows:
            for i in json.loads(r.items) if r.items else []:
                name = i["name"].strip()
                out[names.setdefault(name.lower(), name)] += float(i["amount"] or 0) * self.rate(r)
        return sorted(((k, v) for k, v in out.items() if v > 0), key=lambda x: -x[1])

    def left_out(self, t: Totals) -> str:
        return "Not counted, as there is no exchange rate: " + ", ".join(money(c, v) for c, v in t.left_out().items()) + "." if t.other else ""


def _change(now: float, before: float) -> str:
    if before <= 0:
        return "—"
    return f"{(now - before) / before * 100:+.0f}%"


def _day(d: dt.date) -> str:
    return f"{d.day} {d:%b}"


def _income(rows: list[Income], month: str) -> float:
    return sum(float(i.amount) for i in rows if i.month in (None, month))


def month_pdf(db: Session, user: User, month: str, today: dt.date) -> bytes:
    start, end = bounds(month)
    m, cur, so_far = Money(user), user.currency, start <= today <= end
    rows = sorted(receipts_between(db, user, start, end), key=lambda r: (r.date, r.id))
    all_, before = m.total(rows), m.total(receipts_between(db, user, *bounds(previous(month)))).total
    spent, days = all_.total, today.day if so_far else end.day
    incomes = db.scalars(select(Income).where(Income.user_id == user.id, or_(Income.month.is_(None), Income.month == month))).all()
    income = _income(incomes, month)
    invested = float(sum(db.scalars(select(Investment.amount).where(Investment.user_id == user.id, Investment.date.between(start, end)))))
    saved = float(sum(db.scalars(select(GoalEntry.amount).join(Goal).where(Goal.user_id == user.id, GoalEntry.date.between(start, end)))))

    pdf = _paper(f"Spending in {start:%B %Y}", f"{user.name}  ·  made on {_day(today)} {today.year}" + ("  ·  the month isn't over yet" if so_far else ""))
    pdf.figures([("Spent", money(cur, spent)), ("Income", money(cur, income) if income else "—"),
                 ("Income less spending", money(cur, income - spent) if income else "—"), ("Receipts", str(len(rows))),
                 (f"Spent in {start - dt.timedelta(days=1):%B}", money(cur, before)), ("Change", _change(spent, before)),
                 ("A day on average", money(cur, spent / days)), ("Tax on receipts", money(cur, sum(float(r.tax or 0) * m.rate(r) for r in rows))),
                 *([("Invested", money(cur, invested))] if invested else []), *([("Put into goals", money(cur, saved))] if saved else [])])
    if all_.other:
        pdf.note(m.left_out(all_))
    if not rows:
        pdf.head("No receipts")
        pdf.note("Nothing was recorded for this month.")
        return bytes(pdf.output())

    per_day = defaultdict(float)
    for r in rows:
        per_day[r.date] += m.worth(r)
    pdf.head("Day by day", 52)
    pdf.columns([per_day.get(start + dt.timedelta(days=n), 0) for n in range(end.day)], [str(n + 1) for n in range(end.day)])
    top_day = max(per_day, key=per_day.get)
    if per_day[top_day] > 0:
        pdf.note(f"Most on {_day(top_day)}: {money(cur, per_day[top_day])}.")
    pdf.head("By category")
    pdf.bars(m.by(rows, lambda r: r.category or "Other"), cur, spent)
    pdf.head("By payment method")
    pdf.bars(m.by(rows, lambda r: r.payment or "Not shown"), cur, spent)
    pdf.head("Top shops")
    pdf.bars(m.by(rows, lambda r: r.vendor or "Unnamed")[:10], cur, spent)
    if items := m.items(rows)[:10]:
        pdf.head("Top items")
        pdf.bars(items, cur, spent)
    big = [r for r in sorted(rows, key=m.worth, reverse=True) if m.worth(r) > 0][:5]
    pdf.head("Biggest purchases", 50)
    pdf.table([("Date", 24, "L"), ("Shop", 80, "L"), ("Category", 40, "L"), ("Amount", 36, "R")],
              [[_day(r.date), r.vendor or "Unnamed", r.category, money(cur, m.worth(r))] for r in big])

    if use := budget_use(db, user, end):
        pdf.head("Budgets")
        pdf.table([("Budget", 56, "L"), ("Limit", 34, "R"), ("Spent", 34, "R"), ("Left", 34, "R"), ("Used", 22, "R")],
                  [[b["name"], money(cur, b["limit"]), money(cur, b["spent"].total), money(cur, b["limit"] - b["spent"].total),
                    f"{b['spent'].total / b['limit'] * 100:.0f}%" if b["limit"] > 0 else "—"] for b in use])
        if not so_far:
            pdf.note("Measured against today's limits, as earlier ones are not kept.")
    bills = db.scalars(select(Bill).where(Bill.user_id.in_(shared_ids(user))).order_by(Bill.due_day)).all()
    if so_far and bills:  # only the last month paid is kept, so older months can't be told
        pdf.head("Monthly bills")
        pdf.table([("Bill", 80, "L"), ("Due day", 24, "R"), ("Amount", 40, "R"), ("", 36, "R")],
                  [[b.name, b.due_day, "Varies" if b.amount is None else money(cur, float(b.amount)), "Paid" if b.paid_for == month else "Not paid yet"] for b in bills])
    pdf.head("All receipts")
    pdf.table([("Date", 18, "L"), ("Shop", 58, "L"), ("Category", 32, "L"), ("Paid by", 18, "L"), ("Tax", 24, "R"), ("Your share", 30, "R")],
              [[_day(r.date), r.vendor or "Unnamed", r.category, r.payment or "—", money(r.currency, float(r.tax)) if r.tax else "—",
                "—" if r.total is None else money(r.currency, share(r))] for r in rows[:MOST_ROWS]])
    if len(rows) > MOST_ROWS:
        pdf.note(f"And {len(rows) - MOST_ROWS} more, which are in the totals above.")
    return bytes(pdf.output())


def year_pdf(db: Session, user: User, year: int, today: dt.date) -> bytes:
    m, cur = Money(user), user.currency
    keys = [f"{year}-{n:02d}" for n in range(1, 13)]
    so_far = year == today.year
    rows = receipts_between(db, user, dt.date(year, 1, 1), dt.date(year, 12, 31))
    all_, per = m.total(rows), {k: [] for k in keys}
    for r in rows:
        per[f"{r.date:%Y-%m}"].append(r)
    spent = {k: m.total(v).total for k, v in per.items()}
    total, last = all_.total, m.total(receipts_between(db, user, dt.date(year - 1, 1, 1), dt.date(year - 1, 12, 31))).total
    incomes = db.scalars(select(Income).where(Income.user_id == user.id, or_(Income.month.is_(None), Income.month.in_(keys)))).all()
    # Income is only known from when it was added, so months before the first receipt don't count it.
    first = min((k for k in keys if per[k]), default=None)
    counted = [k for k in keys if first and first <= k <= f"{today:%Y-%m}"]
    income = {k: _income(incomes, k) if k in counted else 0 for k in keys}
    plan = {x["month"]: x["to_spend"] for x in year_out(db, user, today).get("months", [])}
    name = lambda k: f"{bounds(k)[0]:%B}"  # noqa: E731

    pdf = _paper(f"Your {year} in money", f"{user.name}  ·  made on {_day(today)} {today.year}" + ("  ·  the year isn't over yet" if so_far else ""))
    active = [k for k in counted if spent[k] > 0]
    whole = [k for k in active if k != f"{today:%Y-%m}"] or active  # a month that isn't over can't be the lowest yet
    most, least = (max(active, key=spent.get), min(whole, key=spent.get)) if active else (None, None)
    came = sum(income.values())
    pdf.figures([("Spent", money(cur, total)), ("Income", money(cur, came) if came else "—"), ("Income less spending", money(cur, came - total) if came else "—"),
                 ("Receipts", str(len(rows))), ("A month on average", money(cur, total / len(counted)) if counted else "—"), (f"Spent in {year - 1}", money(cur, last)),
                 ("Change", _change(total, last)), ("Tax on receipts", money(cur, sum(float(r.tax or 0) * m.rate(r) for r in rows)))])
    if all_.other:
        pdf.note(m.left_out(all_))
    if not rows:
        pdf.head("No receipts")
        pdf.note("Nothing was recorded for this year.")
        return bytes(pdf.output())
    if most:
        pdf.head("Where the year peaked")
        pdf.set_font("d", size=9.5)
        pdf.set_text_color(*INK)
        cats = m.by(per[most], lambda r: r.category or "Other")
        lines = [f"Most spent: {name(most)}, {money(cur, spent[most])}" + (f", mainly on {cats[0][0]} ({money(cur, cats[0][1])})." if cats else ".")]
        if least != most:
            lines.append(f"Least spent: {name(least)}, {money(cur, spent[least])}.")
        for x in lines:
            pdf.multi_cell(0, 5.5, pdf.text_of(x), new_x="LMARGIN", new_y="NEXT")
    pdf.head("Month by month", 120)
    pdf.columns([spent[k] for k in keys], [calendar.month_abbr[n] for n in range(1, 13)], [plan.get(k) for k in keys])
    if any(k in plan for k in keys):
        pdf.note("The red lines are the budgets of your year plan.")
    table = []
    for k in keys:
        cats = m.by(per[k], lambda r: r.category or "Other")
        known = k in counted
        over = spent[k] - plan[k] if k in plan and known else None
        table.append([name(k), money(cur, spent[k]) if known else "—", money(cur, plan[k]) if k in plan else "—",
                      "—" if over is None else f"{money(cur, abs(over))} {'over' if over > 0 else 'left'}",
                      money(cur, income[k]) if income[k] else "—", cats[0][0] if cats else "—"])
    pdf.table([("Month", 24, "L"), ("Spent", 32, "R"), ("Budget", 32, "R"), ("Against budget", 36, "R"), ("Income", 30, "R"), ("  Most on", 26, "L")],
              table, keys.index(most) if most else None)
    pdf.head("By category")
    cats = m.by(rows, lambda r: r.category or "Other")
    pdf.bars(cats, cur, total)
    pdf.head("Each category, month by month", 50)
    short = lambda v: "" if v < 0.5 else f"{v:,.0f}" if v < 1e5 else f"{v / 1e6:.2f}m" if v >= 1e6 else f"{v / 1e3:.0f}k"  # noqa: E731
    grid = {k: dict(m.by(per[k], lambda r: r.category or "Other")) for k in keys}
    pdf.table([("", 30, "L"), *((calendar.month_abbr[n], 12.5, "R") for n in range(1, 13))], [[c, *(short(grid[k].get(c, 0)) for k in keys)] for c, _ in cats])
    pdf.note(f"In {pdf.text_of(cur)}, rounded.")
    pdf.head("By payment method")
    pdf.bars(m.by(rows, lambda r: r.payment or "Not shown"), cur, total)
    pdf.head("Top shops")
    pdf.bars(m.by(rows, lambda r: r.vendor or "Unnamed")[:12], cur, total)
    if items := m.items(rows)[:12]:
        pdf.head("Top items")
        pdf.bars(items, cur, total)
    pdf.head("Biggest purchases", 50)
    big = [r for r in sorted(rows, key=m.worth, reverse=True) if m.worth(r) > 0][:15]
    pdf.table([("Date", 24, "L"), ("Shop", 80, "L"), ("Category", 40, "L"), ("Amount", 36, "R")],
              [[_day(r.date), r.vendor or "Unnamed", r.category, money(cur, m.worth(r))] for r in big])
    return bytes(pdf.output())


def _file(data: bytes, name: str) -> Response:
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}.pdf"', "Cache-Control": "no-store"})


@router.get("/month")
def month_report(month: Month, user: CurrentUser, db: Db):
    if not 1 <= int(month[5:]) <= 12 or not 2000 <= int(month[:4]) <= 2100:
        raise HTTPException(422, "No such month.")
    return _file(month_pdf(db, user, month, today_for(user)), f"budget-buddy-{month}")


@router.get("/year")
def year_report(year: int, user: CurrentUser, db: Db):
    if not 2000 <= year <= 2100:
        raise HTTPException(422, "No such year.")
    return _file(year_pdf(db, user, year, today_for(user)), f"budget-buddy-{year}")
