"""Buddy, its tools, photo reading and the MCP server, against a stand-in for Google Gemini."""

import asyncio
import base64
import datetime as dt
import json
import sys

import pytest
from google import genai
from sqlalchemy import select
from sqlalchemy.orm import Session

from test_api import BILL, account, outbox  # noqa: F401  (first, because it points the app at a test database)

from app import assistant, db, extract, gemini, mcp_server, tools
from fake_gemini import FakeGemini, call, text

JPG = b"\xff\xd8\xff" + bytes(5000)
MONTH = dt.date.today().strftime("%Y-%m")


@pytest.fixture
def ai(monkeypatch):
    """One model, so that every request takes the next scripted reply."""
    fake = FakeGemini()
    monkeypatch.setattr(gemini, "_client", genai.Client(api_key="test", vertexai=False, http_options={"base_url": fake.url, "retry_options": {"attempts": 1}}))
    monkeypatch.setattr(gemini, "_busy", {})
    monkeypatch.setattr(gemini, "PATIENCE", 0)
    monkeypatch.setenv("GEMINI_MODEL", "one")
    yield fake
    fake.server.shutdown()


def events(r):
    assert r.status_code == 200, r.text
    return [e for e in map(json.loads, r.text.splitlines()) if e["t"] != "kept"]


def say(c, words="", *files):
    return events(c.post("/api/chat", data={"text": words}, files=[("files", (n, d, "image/jpeg")) for n, d in files]))


def kinds(ev):
    return [e["t"] for e in ev]


def results(request):
    """The tool results sent since Gemini's last answer."""
    out = []
    for step in reversed(request["input"]):
        if step["type"] in ("thought", "function_call", "model_output"):
            break
        if step["type"] == "function_result":
            out.insert(0, step)
    return out


def test_scan_a_photo(ai):
    c, _ = account()
    c.get("/api/chat")
    ai.replies = lambda req: (
        [text("All saved.")] if results(req) else
        [{"type": "thought", "signature": "c2ln"}, text("Reading."),
         call("add_receipts", receipts=[{"vendor": "Café", "date": "2026-12-01", "total": 120, "currency": "Rs.", "confidence": .9,
                                         "file": int(req["input"][-1]["content"][0]["text"].split()[1][:-1]),
                                         "items": [{"name": "Tea", "qty": 2, "amount": 120}]}])])
    ev = say(c, "", ("tea.jpg", JPG))
    assert kinds(ev) == ["text", "doing", "did", "text", "end"] and ev[-1]["changed"]
    [r] = c.get("/api/receipts").json()
    assert (r["vendor"], r["total"], r["currency"], r["items"][0]["name"]) == ("Café", 120, "₹", "Tea")
    assert c.get(r["image"]).content == JPG
    first, second = ai.requests
    assert base64.b64decode(first["input"][0]["content"][1]["data"]) == JPG and not first["store"]
    # What was sent before is sent again unchanged, with Gemini's reasoning.
    assert second["input"][:1] == first["input"] and second["input"][1] == {"type": "thought", "signature": "c2ln"}
    assert first["tools"] == second["tools"] and first["system_instruction"] == second["system_instruction"]
    shown = c.get("/api/chat").json()["messages"]
    assert [m["who"] for m in shown] == ["me", "bot", "did", "bot"]
    assert c.get(f"/api/chat/files/{shown[0]['files'][0]['id']}").content == JPG
    other, _ = account()
    assert other.get(f"/api/chat/files/{shown[0]['files'][0]['id']}").status_code == 404
    assert other.get("/api/chat").json()["messages"] == []
    assert c.delete("/api/chat").status_code == 204
    assert c.get("/api/chat").json()["messages"] == [] and len(c.get("/api/receipts").json()) == 1


def test_deleting_needs_agreement(ai):
    c, _ = account()
    rid = c.post("/api/receipts", json=BILL).json()["id"]
    ai.replies = [[call("delete_receipts", ids=[rid])], [text("Kept.")], [call("delete_receipts", ids=[rid])], [text("Gone.")],
                      [call("restore_receipts", ids=[rid])], [text("Back.")], [call("delete_receipts", ids=[rid])], [text("Fine.")]]
    ev = say(c, "delete it")
    assert kinds(ev) == ["doing", "ask", "end"] and "Café" in ev[1]["v"][0] and len(c.get("/api/receipts").json()) == 1
    assert c.get("/api/chat").json()["ask"] == ev[1]["v"]
    ev = events(c.post("/api/chat/decide", json={"allow": False}))
    assert results(ai.requests[-1])[0]["is_error"] and not ev[-1]["changed"] and len(c.get("/api/receipts").json()) == 1
    say(c, "really")
    assert events(c.post("/api/chat/decide", json={"allow": True}))[-1]["changed"]
    assert c.get("/api/receipts").json() == []
    assert c.post("/api/chat/decide", json={"allow": True}).status_code == 409
    say(c, "undo")
    assert len(c.get("/api/receipts").json()) == 1
    # Writing something else instead of agreeing means no.
    say(c, "delete again")
    say(c, "no, wait")
    assert results(ai.requests[-1])[0]["is_error"] and len(c.get("/api/receipts").json()) == 1


def test_changing_many_needs_agreement(ai):
    c, _ = account()
    ids = [c.post("/api/receipts", json=BILL).json()["id"] for _ in range(6)]
    ai.replies = [[call("update_receipts", ids=ids[:5], category="Travel")], [text("ok")], [call("update_receipts", ids=ids, category="Health")]]
    assert "ask" not in kinds(say(c, "five"))
    assert "ask" in kinds(say(c, "six"))
    assert {r["category"] for r in c.get("/api/receipts").json()} == {"Travel", "Food"}


def test_tools_stay_inside_the_account(ai):
    a, _ = account()
    b, _ = account()
    rid = a.post("/api/receipts", json=BILL).json()["id"]
    bid = a.post("/api/bills", json={"name": "Rent", "amount": 5, "due_day": 1}).json()["id"]
    gid = a.post("/api/goals", json={"name": "Trip", "target": 100}).json()["id"]
    ai.replies = [[call("search_receipts"), call("update_receipts", ids=[rid], vendor="X"), call("delete_receipts", ids=[rid]),
                       call("record_bill_payment", bill_id=bid), call("delete_bill", bill_id=bid), call("add_to_goal", goal_id=gid, amount=5),
                       call("delete_goal", goal_id=gid), call("add_receipts", receipts=[{"confidence": 1, "file": 1}]),
                       call("add_receipts", receipts=[{"confidence": 1, "category": "Nope"}]), call("made_up")], [text("Nothing.")]]
    say(b, "try")
    out = results(ai.requests[-1])
    assert json.loads(out[0]["result"][0]["text"])["receipts"] == [] and all(x["is_error"] for x in out[1:]) and len(out) == 10
    assert a.get("/api/receipts").json()[0]["vendor"] == BILL["vendor"] and len(a.get("/api/bills").json()) == 1
    assert b.get("/api/receipts").json() == []


def test_failures_take_the_message_back(ai):
    c, _ = account()
    for reply, words in ((401, "not accept"), (429, "free limit"), (500, "very busy"), (400, "could not handle"), ([], "no answer"),
                         (("failed", []), "half-way"), (("incomplete", [call("search_receipts")]), "too much")):
        ai.replies = [reply]
        ev = say(c, "hello", ("a.jpg", JPG))
        assert ev[-2]["t"] == "error" and ev[-2]["undo"] and words in ev[-2]["v"]
        assert c.get("/api/chat").json()["messages"] == []
    # Once something was done the conversation is kept, and can go on.
    ai.replies = [[call("set_budget", kind="category", name="Food", monthly_limit=50)], 500, [text("Hi again")]]
    ev = say(c, "budget")
    assert not ev[-2]["undo"] and ev[-1]["changed"] and c.get("/api/budget").json()["cat_limits"] == {"Food": 50}
    assert say(c, "go on")[0]["v"] == "Hi again"


def test_chat_limits(ai, monkeypatch):
    c, _ = account()
    assert c.post("/api/chat", data={"text": " "}).status_code == 422
    assert c.post("/api/chat", files=[("files", ("a.jpg", b"<html>", "image/jpeg"))]).status_code == 415
    lock = assistant._Lock(c.get("/api/account").json()["id"])
    assert c.post("/api/chat", data={"text": "hi"}).status_code == 409 and c.delete("/api/chat").status_code == 409
    lock.release()
    monkeypatch.setattr(assistant, "MAX_CHAT_BYTES", 10)
    assert c.post("/api/chat", files=[("files", ("a.jpg", JPG, "image/jpeg"))]).status_code == 409
    monkeypatch.setattr(assistant, "MESSAGE_LIMIT", 1)
    ai.replies = [[text("hi")]]
    say(c, "hi")
    assert c.post("/api/chat", data={"text": "hi"}).status_code == 429


def test_without_a_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "your-key-here")
    monkeypatch.setattr(gemini, "_client", None)
    monkeypatch.setattr(gemini, "load_dotenv", lambda _: None)
    c, _ = account()
    assert not c.get("/api/chat").json()["ready"]
    r = c.post("/api/chat", data={"text": "hi"})
    assert r.status_code == 503 and "GEMINI_API_KEY" in r.json()["detail"]
    r = c.post("/api/extract", files={"file": ("a.jpg", JPG, "image/jpeg")})
    assert r.status_code == 503 and "GEMINI_API_KEY" in r.json()["detail"]


def test_another_model_takes_over(ai, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "big, middle ,small")
    monkeypatch.setattr(gemini, "FIRST", 1)
    c, _ = account()
    ai.replies = ["hang", 503, [text("Hi")]]
    assert kinds(say(c, "hello")) == ["text", "end"]
    assert [r["model"] for r in ai.requests] == ["big", "middle", "small"]
    ai.replies = [[text("Hi")]]  # the busy ones are not tried first again
    say(c, "again")
    assert ai.requests[-1]["model"] == "small"
    monkeypatch.setattr(gemini, "_busy", {})
    ai.replies = [[text('{"vendor": "Shop"}')]]  # a bill starts with the fastest
    assert extract.extract_receipt(JPG)["vendor"] == "Shop" and ai.requests[-1]["model"] == "small"
    ai.replies = [400]  # no other model could do better
    with pytest.raises(Exception):
        extract.extract_receipt(JPG)
    assert ai.replies == []


def test_an_answer_that_breaks_off_starts_again(ai, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "big,small")
    c, _ = account()
    ai.replies = [("failed", [text("Food: 12.")]), [text("Food: 1250")]]
    assert kinds(say(c, "hello")) == ["text", "again", "text", "end"]
    assert [m["text"] for m in c.get("/api/chat").json()["messages"]] == ["hello", "Food: 1250"]


def test_reading_a_bill(ai):
    c, _ = account()
    pdf = b"%PDF-1.4 test"

    def read(**fields):
        ai.replies = [[text(json.dumps({"vendor": "Power Co", "confidence": .9, "currency": "INR", **fields}))]]
        return c.post("/api/extract", files={"file": ("a.pdf", pdf, "application/pdf")}).json()

    got = read(total=1234.5, total_line="Grand Total: Rs 1,234.50", unsure=["date", "made up"])
    assert (got["vendor"], got["total"], got["currency"], got["unsure"]) == ("Power Co", 1234.5, "₹", ["date"])
    part = ai.requests[0]["input"][0]["content"][1]
    assert part["type"] == "document" and part["mime_type"] == "application/pdf" and base64.b64decode(part["data"]) == pdf
    assert ai.requests[0]["response_format"]["schema"]["properties"]["category"]["enum"] == extract.CATEGORIES
    # A total that isn't on the bill is dropped, however sure the model says it is.
    for line in (None, "Subtotal 1,234.50", "Total 1,324.50"):
        got = read(total=1234.5, total_line=line)
        assert got["total"] is None and got["unsure"] == ["total"]
    assert read(total=500, total_line="TOTAL 500")["total"] == 500 and read(total=500, total_line="Total ₹500.00")["total"] == 500
    ai.replies = [[text("sorry")]]
    assert c.post("/api/extract", files={"file": ("a.pdf", pdf, "application/pdf")}).status_code == 422
    ai.replies = [429]
    assert c.post("/api/extract", files={"file": ("a.pdf", pdf, "application/pdf")}).status_code == 429


def run(email, name, /, **args):
    with Session(db.get_engine()) as s:
        user = s.scalar(select(db.User).where(db.User.email == email))
        tool = tools.CHAT[name]
        out, _ = tools.call(tool, tools.Context(s, user, None), tools.parse(tool, args))
        return json.loads(tools.as_text(out))


def test_totals_and_currencies():
    c, email = account()
    c.put("/api/account", json={"rates": {"USD": 80}})
    for total, cur, date, items in ((100, "₹", f"{MONTH}-01", [{"name": "Milk", "amount": 60}, {"name": "milk", "amount": 40}]),
                                    (2, "$", f"{MONTH}-02", []), (5, "€", f"{MONTH}-02", []), (7, "₹", "2020-01-01", [])):
        c.post("/api/receipts", json={**BILL, "total": total, "currency": cur, "date": date, "items": items})
    s = run(email, "summarize_spending", date_from=f"{MONTH}-01", group_by="month")
    assert s["all"] == {"receipts": 3, "total": 260, "currency": "₹", "not_included_no_exchange_rate": {"€": 5}}
    assert run(email, "summarize_spending", group_by="item")["groups"] == [{"name": "Milk", "receipts": 2, "total": 100, "currency": "₹"}]
    run(email, "set_budget", kind="category", name="Food", monthly_limit=300)
    assert run(email, "get_bills_budgets_goals")["budgets"][0]["left"] == 40
    run(email, "set_budget", kind="category", name="Food", monthly_limit=None)
    assert run(email, "get_bills_budgets_goals")["budgets"] == []
    f = run(email, "search_receipts", text="milk", min_total=50, date_to="2030-01-01", category="Food", tag="OFFICE", sort="highest_total")
    assert f["found"]["receipts"] == 1 and f["receipts"][0]["total"] == 100
    assert run(email, "search_receipts", text="%")["found"]["receipts"] == 0


def test_paying_a_bill():
    c, email = account()
    rent = run(email, "save_bill", name="Rent", amount=500, due_day=31)["bill"]["id"]
    power = run(email, "save_bill", name="Power", due_day=5)["bill"]["id"]
    rid = run(email, "add_receipts", receipts=[{"vendor": "Power Co", "total": 70, "confidence": 1}])["saved"][0]["id"]
    with pytest.raises(tools.ToolError, match="varies"):
        run(email, "record_bill_payment", bill_id=power)
    run(email, "record_bill_payment", bill_id=power, receipt_id=rid)
    run(email, "record_bill_payment", bill_id=rent)
    with pytest.raises(tools.ToolError, match="already"):
        run(email, "record_bill_payment", bill_id=rent)
    assert sorted(r["total"] for r in c.get("/api/receipts").json()) == [70, 500]
    assert all(b["paid_this_month"] for b in run(email, "get_bills_budgets_goals")["bills"])


def test_updating_receipts():
    c, email = account()
    rid = c.post("/api/receipts", json={**BILL, "items": [{"name": "Tea", "amount": 5}]}).json()["id"]
    run(email, "update_receipts", ids=[rid], total=9, reviewed=True, add_tags=["Trip", "OFFICE"], remove_tags=["claim back"])
    [r] = c.get("/api/receipts").json()
    assert (r["total"], r["vendor"], r["tags"], r["items"][0]["name"], r["reviewed"]) == (9, BILL["vendor"], ["office", "Trip"], "Tea", True)
    for bad in ({"ids": [rid]}, {"ids": [rid, 10**9], "total": 1}, {"ids": [rid], "add_tags": [str(n) for n in range(9)]}):
        with pytest.raises(tools.ToolError):
            run(email, "update_receipts", **bad)
    again = run(email, "add_receipts", receipts=[{"vendor": BILL["vendor"].upper(), "date": BILL["date"], "total": 9, "confidence": .5}])["saved"][0]
    assert again["possible_duplicate_of"] == rid and again["needs_review"]


def test_splitting_by_chat():
    c, email = account()
    ravi = {"name": "Ravi", "amount": 40}
    new = {"vendor": "Cafe", "date": f"{MONTH}-01", "total": 100, "confidence": 1, "keep_until": "2030-01-31"}
    with pytest.raises(tools.ToolError, match="more than the total"):
        run(email, "add_receipts", receipts=[{**new, "splits": [{**ravi, "amount": 101}]}])
    rid = run(email, "add_receipts", receipts=[new])["saved"][0]["id"]
    run(email, "update_receipts", ids=[rid], splits=[ravi])
    with pytest.raises(tools.ToolError, match="more than the total"):
        run(email, "update_receipts", ids=[rid], total=30)
    [r] = c.get("/api/receipts").json()
    assert (r["total"], r["keep_until"], r["splits"]) == (100, "2030-01-31", [{**ravi, "paid": False}])
    assert run(email, "search_receipts")["found"]["total"] == 60 and run(email, "summarize_spending")["all"]["total"] == 60
    assert run(email, "get_month_plan")["owed_to_you"][0]["amount"] == 40
    assert run(email, "mark_paid_back", name="ravi")["settled_receipts"] == [rid]
    with pytest.raises(tools.ToolError, match="doesn't owe"):
        run(email, "mark_paid_back", name="Ravi")
    run(email, "update_receipts", ids=[rid], splits=[])
    assert run(email, "search_receipts")["found"]["total"] == 100


def test_mcp_server(tmp_path, monkeypatch):
    """Starts the real server the way an AI app does, and talks to it."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    import os

    c, email = account()
    (tmp_path / "bill.jpg").write_bytes(JPG)
    (tmp_path / "secret.txt").write_text("secret")
    env = {**os.environ, "MCP_USER": email, "PYTHONPATH": os.getcwd()}

    async def talk():
        async with stdio_client(StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"], env=env)) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                names = {t.name: t for t in (await s.list_tools()).tools}
                add = lambda f: s.call_tool("add_receipts", {"receipts": [{"vendor": "Shop", "total": 5, "confidence": 1, "file": str(f)}]})
                return names, await add(tmp_path / "bill.jpg"), await add(tmp_path / "secret.txt"), await add(tmp_path / "missing.jpg")

    names, good, *bad = asyncio.run(talk())
    assert set(names) == set(tools.LOCAL)
    assert not good.model_dump(by_alias=True)["isError"] and all(b.model_dump(by_alias=True)["isError"] for b in bad)
    [r] = c.get("/api/receipts").json()
    assert r["vendor"] == "Shop" and c.get(r["image"]).content == JPG
    monkeypatch.delenv("MCP_USER", raising=False)
    monkeypatch.setattr(mcp_server, "load_dotenv", lambda _: None)
    with pytest.raises(tools.ToolError, match="MCP_USER"):
        mcp_server.use("search_receipts", {})
