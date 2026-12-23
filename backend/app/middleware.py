"""What runs around every request (Guard): a request id and timing, security headers, a size limit,
rate limits, and an answer in JSON when something breaks.

Plain ASGI rather than @app.middleware("http"), which holds back each answer until it is complete:
Buddy's answers are streamed, and the backup is sent one photo at a time.

main.py wraps the whole app in Guard (App.build_middleware_stack) instead of calling app.add_middleware.
When building, Vercel looks at app.user_middleware, and if anything is there it stops serving the
frontend from its CDN, so every page would go to the function, which has no copy of it: the site
answered / with 404. Guard doesn't protect those files (vercel.json gives them the same headers),
and the setting meant for this, `cdn = true`, is read from backend/, where it can't go next to requirements.txt.
Being outside FastAPI's own error handling, Guard leaves unexpected errors to error_page.
"""

import ipaddress
import json
import logging
import random
import re
import time
import uuid
from dataclasses import dataclass

from sqlalchemy import delete
from sqlalchemy.dialects import postgresql, sqlite
from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .db import RateLimit, get_engine
from .hosting import ON_VERCEL

log = logging.getLogger("uvicorn.error")

MAX_BODY = 40 * 1024 * 1024  # ten 3 MB photos for Buddy, and the rest. Vercel stops anything over 4.5 MB itself.
SLOW = 5.0  # seconds; slower answers are logged

# The page may run scripts only from this site; styles and fonts may also come from Google Fonts.
# Photos and PDFs are shown from blob: and data: addresses before they are saved.
# Vercel serves the page itself, so vercel.json has the same headers (a test compares them).
CSP = "; ".join((
    "default-src 'self'", "script-src 'self'", "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com", "img-src 'self' data: blob:", "media-src 'self' blob:",
    "frame-src 'self' blob: data:", "connect-src 'self'", "worker-src 'self'", "manifest-src 'self'",
    "object-src 'none'", "base-uri 'none'", "form-action 'self'", "frame-ancestors 'self'"))
HEADERS = {  # on every answer
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "SAMEORIGIN",  # a receipt's PDF is shown in a frame on the page itself
    "Permissions-Policy": "camera=(self), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
HSTS = "max-age=31536000; includeSubDomains"


@dataclass(frozen=True)
class Rule:
    """At most `most` requests in `seconds` from one place, to the paths given (one ending in / covers all below it)."""

    name: str
    methods: frozenset[str]
    paths: tuple[str, ...]
    most: int
    seconds: int

    def covers(self, method: str, path: str) -> bool:
        return method in self.methods and any(path == p or (p.endswith("/") and path.startswith(p)) for p in self.paths)


WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Signing in, signing up and passwords have their own, stricter count in auth.py (the attempts table).
OWN_LIMITS = ("/api/login", "/api/signup", "/api/forgot", "/api/reset", "/api/logout")
RULES = [  # the first that covers a request counts it
    Rule("ai", frozenset({"POST"}), ("/api/extract", "/api/chat"), 30, 60),  # everyone shares one Gemini limit
    Rule("backup", frozenset({"GET"}), ("/api/backup",), 10, 3600),  # loads every photo
    Rule("reports", frozenset({"GET"}), ("/api/report/",), 40, 600),  # drawing a PDF takes a while
    Rule("rates", frozenset({"POST"}), ("/api/account/rates",), 30, 3600),  # asks another site
    Rule("changes", WRITES, ("/api/",), 120, 60),
]


def rule_for(method: str, path: str) -> Rule | None:
    if path in OWN_LIMITS:
        return None
    return next((r for r in RULES if r.covers(method, path)), None)


def place(scope: dict, headers: dict[str, str]) -> str:
    """Where the request comes from. Counted by address rather than by account, so a made-up session
    cookie can't get round it. On Vercel x-real-ip is set by Vercel itself (see hosting.client_ip).
    An IPv6 address counts as its /64 network, because one device can easily use many of those."""
    ip = headers.get("x-real-ip", "") if ON_VERCEL else ""
    ip = ip or (scope.get("client") or ("",))[0] or ""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip[:45] or "unknown"
    return str(ipaddress.ip_network(f"{addr}/64", strict=False)) if addr.version == 6 else str(addr)


def count(bucket: str, slot: int, until: int) -> int:
    """Count one more request in this slot, and return how many there are. Several servers may count
    at once, so it is one statement: add the row, or add one to it."""
    engine = get_engine()
    insert = postgresql.insert if engine.dialect.name == "postgresql" else sqlite.insert
    add = insert(RateLimit).values(bucket=bucket, slot=slot, hits=1, until=until)
    add = add.on_conflict_do_update(index_elements=[RateLimit.bucket, RateLimit.slot], set_={"hits": RateLimit.hits + 1}).returning(RateLimit.hits)
    with Session(engine) as s:
        hits = s.execute(add).scalar_one()
        if random.random() < 0.02:  # now and then, forget slots that are over
            s.execute(delete(RateLimit).where(RateLimit.until < int(time.time())))
        s.commit()
    return hits


_broken_until = 0.0  # only spares a database that is down a second wait per request; nothing depends on it


async def check(rule: Rule, who: str) -> tuple[int, int] | None:
    """(requests left, seconds until the count starts again), or None when it can't be counted.
    A broken or missing database lets requests through: the routes then answer for themselves."""
    global _broken_until
    now = time.time()
    if now < _broken_until:
        return None
    slot = int(now // rule.seconds)
    until = (slot + 1) * rule.seconds
    try:
        hits = await run_in_threadpool(count, f"{rule.name} {who}"[:120], slot, until)
    except Exception as e:
        log.debug("Rate limit not counted: %s", type(e).__name__)
        _broken_until = time.time() + 30
        return None
    return rule.most - hits, max(1, int(until - now + 0.999))


def wait_text(seconds: int) -> str:
    return f"{seconds // 60} minutes" if seconds >= 120 else "a second" if seconds == 1 else f"{seconds} seconds"


class TooLarge(Exception):
    pass


def failed(request_id: str) -> str:
    return f"Something went wrong on the server. If it keeps happening, mention code {request_id}."


def error_page(request: Request, _: Exception) -> JSONResponse:
    """The answer to an unexpected error (registered for Exception in main.py). What went wrong stays in the log."""
    request_id = request.scope.get("request_id", "")
    return JSONResponse({"detail": failed(request_id), "request_id": request_id}, 500)


def _json(status: int, detail: str, request_id: str, extra: dict[str, str] | None = None) -> tuple[dict, dict]:
    body = json.dumps({"detail": detail, "request_id": request_id}).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    headers += [(k.lower().encode(), v.encode()) for k, v in (extra or {}).items()]
    return {"type": "http.response.start", "status": status, "headers": headers}, {"type": "http.response.body", "body": body}


class Guard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        start = time.perf_counter()
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        method, path = scope["method"], scope["path"]
        given = headers.get("x-request-id", "")
        vercel = headers.get("x-vercel-id", "") if ON_VERCEL else ""  # set by Vercel, so its logs can be found by it
        request_id = given if re.fullmatch(r"[A-Za-z0-9._:-]{8,64}", given) else (vercel[:64] or uuid.uuid4().hex[:16])
        secure = scope.get("scheme") == "https" or headers.get("x-forwarded-proto") == "https"
        state = {"started": False, "finished": False, "status": 0, "too_large": False}
        scope["request_id"] = request_id  # for error_page
        limits: dict[str, str] = {}
        too_large = f"That is too large. Send at most {MAX_BODY // 1024 // 1024} MB at a time."

        async def reply(status: int, detail: str, extra: dict[str, str] | None = None):
            head, body = _json(status, detail, request_id, extra)
            await send_out(head)
            await send_out(body)

        async def send_out(message):
            if state["too_large"]:  # the route answered a body cut short (FastAPI calls that a 400): say what happened
                if message["type"] == "http.response.start":
                    state["too_large"] = False
                    head, body = _json(413, too_large, request_id)
                    await send_out(head)
                    await send_out(body)
                    state["too_large"] = "sent"
                return
            if message["type"] == "http.response.start":
                state["started"], state["status"] = True, message["status"]
                out = [(k, v) for k, v in message.get("headers", []) if k.lower() not in LOWER]
                kind = next((v for k, v in out if k.lower() == b"content-type"), b"")
                extra = {**HEADERS, "X-Request-ID": request_id, "Server-Timing": f"app;dur={(time.perf_counter() - start) * 1000:.1f}", **limits}
                if kind.startswith(b"text/html"):
                    extra["Content-Security-Policy"] = CSP
                if secure:
                    extra["Strict-Transport-Security"] = HSTS
                message = {**message, "headers": out + [(k.lower().encode(), v.encode("latin-1")) for k, v in extra.items()]}
            elif message["type"] == "http.response.body" and not message.get("more_body"):
                state["finished"] = True
            await send(message)

        # Too large: say so before reading any of it.
        try:
            size = int(headers.get("content-length", "0") or 0)
        except ValueError:
            return await reply(400, "The size of this request is not a number.")
        if size > MAX_BODY:
            return await reply(413, too_large)

        rule = rule_for(method, path)
        if rule:
            got = await check(rule, place(scope, headers))
            if got:
                left, wait = got
                limits.update({"RateLimit-Limit": str(rule.most), "RateLimit-Remaining": str(max(0, left)), "RateLimit-Reset": str(wait)})
                if left < 0:
                    log.warning("Too many requests (%s) from one place: %s %s", rule.name, method, path)
                    return await reply(429, f"That is a lot at once. Wait {wait_text(wait)}, then try again.", {"Retry-After": str(wait)})

        seen = 0

        async def receive_in():  # a body sent in pieces has no Content-Length to check beforehand
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > MAX_BODY:
                    state["too_large"] = True
                    raise TooLarge
            return message

        try:
            await self.app(scope, receive_in, send_out)
        except Exception as e:
            if not isinstance(e, TooLarge):
                log.exception("Request %s failed: %s %s", request_id, method, path)
            if state["finished"]:  # answered already, by error_page or with the 413 above
                return
            if state["started"]:  # part of the answer is out already; nothing better can be sent
                raise
            state["too_large"] = False
            return await reply(413, too_large) if isinstance(e, TooLarge) else await reply(500, failed(request_id))
        finally:
            took = time.perf_counter() - start
            if took > SLOW or state["status"] >= 500:
                log.warning("%s %s answered %s in %.1f s (request %s)", method, path, state["status"], took, request_id)


LOWER = {k.lower().encode() for k in (*HEADERS, "x-request-id", "server-timing", "content-security-policy", "strict-transport-security")}
