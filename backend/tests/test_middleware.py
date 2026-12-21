"""What runs around every request: headers, request ids, the size limit, rate limits and errors."""

import json
import re
from pathlib import Path

import pytest

from test_api import account, outbox  # noqa: F401  (first, because it points the app at a test database)

from fastapi.testclient import TestClient

from app import main, middleware, month
from app.middleware import Rule

ROOT = Path(__file__).resolve().parents[2]


def test_headers_on_every_answer():
    c = TestClient(main.app)
    page, api = c.get("/"), c.get("/api/health")
    for r in (page, api):
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "SAMEORIGIN"
        assert "camera=(self)" in r.headers["permissions-policy"] and r.headers["referrer-policy"] == "same-origin"
        assert re.fullmatch(r"[0-9a-f]{16}", r.headers["x-request-id"]) and r.headers["server-timing"].startswith("app;dur=")
        assert "strict-transport-security" not in r.headers  # only over https
    assert "script-src 'self';" in page.headers["content-security-policy"] and "content-security-policy" not in api.headers
    assert c.get("/api/health", headers={"X-Request-ID": "from-the-caller-1"}).headers["x-request-id"] == "from-the-caller-1"
    assert c.get("/api/health", headers={"X-Request-ID": "no\tgood"}).headers["x-request-id"] != "no\tgood"
    assert "max-age" in TestClient(main.app, base_url="https://testserver").get("/api/health").headers["strict-transport-security"]


def test_vercel_sends_the_same_headers():
    """Vercel serves the page without the app, from the headers in vercel.json."""
    rules = {h["source"]: {x["key"]: x["value"] for x in h["headers"]} for h in json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["headers"]}
    assert rules["/(.*)"] == middleware.HEADERS
    assert rules["/"] == rules["/index.html"] == {"Content-Security-Policy": middleware.CSP}


def test_vercel_still_serves_the_page():
    """When building, Vercel serves a StaticFiles mount itself only if app.user_middleware is empty.
    Otherwise / goes to the function, which has no copy of the frontend, and the site answers 404."""
    from fastapi.staticfiles import StaticFiles
    from starlette.routing import Mount

    assert not main.app.user_middleware
    mount = main.app.router.routes[-1]
    assert isinstance(mount, Mount) and mount.path == "" and isinstance(mount.app, StaticFiles) and mount.app.html
    assert Path(mount.app.directory) == ROOT / "frontend"


def test_the_page_has_nothing_the_policy_blocks():
    """No inline scripts or handlers, and nothing loaded from other sites but Google Fonts."""
    page = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert all("src=" in tag for tag in re.findall(r"<script[^>]*>", page))
    assert not re.search(r"\son[a-z]+\s*=", page)
    for js in (ROOT / "frontend" / "js").glob("*.js"):
        code = js.read_text(encoding="utf-8")
        assert not re.search(r"\beval\(|new Function\(|javascript:|\son[a-z]+=\\?[\"']", code), js.name
    assert set(re.findall(r"https://([^/\"']+)", page)) <= {"fonts.googleapis.com"}
    assert "/js/theme.js" in (ROOT / "frontend" / "sw.js").read_text(encoding="utf-8")


@pytest.fixture
def strict(monkeypatch):
    monkeypatch.setattr(middleware, "RULES", [Rule("ai", frozenset({"POST"}), ("/api/extract",), 2, 60),
                                              Rule("changes", middleware.WRITES, ("/api/",), 3, 3600)])


def test_rate_limits(strict):
    c, _ = account()
    seen = [c.post("/api/goals", json={"name": f"Goal {n}", "target": 100}) for n in range(4)]
    assert [r.status_code for r in seen] == [201, 201, 201, 429]
    assert [r.headers["ratelimit-remaining"] for r in seen] == ["2", "1", "0", "0"]
    stop = seen[-1]
    assert 0 < int(stop.headers["retry-after"]) <= 3600 and stop.headers["ratelimit-limit"] == "3"
    assert stop.json()["detail"].startswith("That is a lot at once. Wait ") and stop.json()["request_id"] == stop.headers["x-request-id"]
    assert c.get("/api/goals").status_code == 200 and len(c.get("/api/goals").json()) == 3  # reading isn't counted
    assert c.post("/api/logout").status_code == 204  # signing in and out count in auth.py instead
    # Counted per place, not per account: someone else is not held up.
    other = TestClient(main.app, client=("203.0.113.9", 5000))
    assert other.post("/api/login", json={"email": "x@example.com", "password": "nope12"}).status_code == 401
    assert other.post("/api/goals", json={"name": "Mine", "target": 1}).status_code == 401  # counted, then refused


def test_rate_limits_let_requests_through_when_they_cannot_count(strict, monkeypatch):
    def broken(*_):
        raise RuntimeError("database down")

    monkeypatch.setattr(middleware, "count", broken)
    monkeypatch.setattr(middleware, "_broken_until", 0.0)
    c, _ = account()
    assert all(c.post("/api/goals", json={"name": f"G{n}", "target": 5}).status_code == 201 for n in range(5))
    assert middleware._broken_until > 0  # and stops trying for a while


def test_where_requests_come_from(monkeypatch):
    scope = {"client": ("2001:db8:1:2:aaaa::1", 1)}
    same = {"client": ("2001:db8:1:2:ffff::9", 1)}
    assert middleware.place(scope, {}) == middleware.place(same, {}) == "2001:db8:1:2::/64"
    assert middleware.place({"client": ("198.51.100.7", 1)}, {"x-real-ip": "1.1.1.1"}) == "198.51.100.7"  # not trusted off Vercel
    monkeypatch.setattr(middleware, "ON_VERCEL", True)
    assert middleware.place({"client": ("10.0.0.1", 1)}, {"x-real-ip": "198.51.100.8"}) == "198.51.100.8"
    assert middleware.place({}, {}) == "unknown"


def test_too_large(monkeypatch):
    monkeypatch.setattr(middleware, "MAX_BODY", 1000)
    c, _ = account()
    r = c.post("/api/goals", content=b"x" * 1001, headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and "too large" in r.json()["detail"]
    # Sent in pieces, without saying how large beforehand.
    r = c.post("/api/goals", content=iter([b'{"name": "', b"x" * 600, b"x" * 600, b'", "target": 5}']), headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.json()["request_id"] == r.headers["x-request-id"]
    assert c.post("/api/goals", json={"name": "Small", "target": 5}).status_code == 201


def test_a_failure_answers_in_json(monkeypatch):
    def broken(*_, **__):
        raise RuntimeError("something unexpected")

    monkeypatch.setattr(month, "plan", broken)
    c, _ = account()
    r = c.get("/api/month")
    assert r.status_code == 500 and r.headers["content-type"] == "application/json"
    assert r.json()["request_id"] == r.headers["x-request-id"] and r.json()["request_id"] in r.json()["detail"]
    assert "unexpected" not in r.text  # what went wrong stays in the log


def test_wait_text():
    assert [middleware.wait_text(s) for s in (1, 45, 119, 120, 3599)] == ["a second", "45 seconds", "119 seconds", "2 minutes", "59 minutes"]
