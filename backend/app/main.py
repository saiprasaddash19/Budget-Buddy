"""Budget Buddy server: serves the frontend, accounts, receipts, budgets and /api/extract.

Run from the backend/ folder:
    uvicorn app.main:app --reload
"""

import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # picks up backend/.env

from fastapi import FastAPI, File, HTTPException, UploadFile  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from sqlalchemy.exc import InterfaceError, OperationalError  # noqa: E402

from . import account, assistant, auth, backup, bills, coins, gemini, goals, hosting, investments, mail, middleware, month, nudges, receipts, reminders, report, streaks, summary, year  # noqa: E402
from .auth import WINDOW_MINUTES, CurrentUser, Db, _count, _record  # noqa: E402
from .db import DatabaseNotConfigured, get_engine  # noqa: E402
from .extract import ExtractionError, extract_receipt  # noqa: E402
from .receipts import ALLOWED_TYPES, MAX_BYTES, check_file  # noqa: E402

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
DB_ERRORS = (DatabaseNotConfigured, OperationalError, InterfaceError)
READ_LIMIT = 60  # bills per user in WINDOW_MINUTES, since everyone shares the same Gemini limit
log = logging.getLogger("uvicorn.error")
hosting.set_time_zone()


def db_problem(e: Exception) -> str:
    return str(e) if isinstance(e, DatabaseNotConfigured) else f"Cannot use the database: {e.orig}"


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        get_engine()
    except DB_ERRORS as e:
        log.error(db_problem(e))
    except Exception:  # pages and /api/health should still work, to show what is wrong
        log.exception("Setting up the database failed")
    stop = reminders.start()
    yield
    stop.set()


class App(FastAPI):
    def build_middleware_stack(self):
        """Request ids, security headers, size and rate limits around everything. Not app.add_middleware,
        because then Vercel stops serving the frontend itself; see the top of middleware.py."""
        return middleware.Guard(super().build_middleware_stack())


app = App(title="Budget Buddy API", lifespan=lifespan)
app.add_exception_handler(Exception, middleware.error_page)
app.include_router(auth.router)
app.include_router(account.router)
app.include_router(receipts.router)
app.include_router(bills.router)
app.include_router(goals.router)
app.include_router(investments.router)
app.include_router(nudges.router)
app.include_router(streaks.router)
app.include_router(coins.router)
app.include_router(report.router)
app.include_router(summary.router)
app.include_router(month.router)
app.include_router(year.router)
app.include_router(backup.router)
app.include_router(assistant.router)
app.include_router(reminders.router)


async def db_unavailable(_, e: Exception):
    log.error(db_problem(e))
    return JSONResponse({"detail": "The database is not available. Check the server log."}, 503)


for _error in DB_ERRORS:
    app.add_exception_handler(_error, db_unavailable)


@app.get("/api/health")
def health():
    """Whether the site has what it needs. Public, so it never shows addresses or keys."""
    try:
        with get_engine().connect():
            database = "ready"
    except DatabaseNotConfigured as e:
        database = str(e)
    except Exception as e:
        log.error("Database check failed: %s", type(e).__name__)
        database = "cannot be reached"
    return {"ok": database == "ready", "database": database, "gemini": "ready" if gemini.ready() else gemini.NO_KEY,
            "email": "ready" if mail.configured() else "not set up", "link_in_emails": mail.public_url()}


@app.post("/api/extract")
def extract(user: CurrentUser, db: Db, file: UploadFile = File(...)):
    media_type = file.content_type or "image/jpeg"
    if media_type not in ALLOWED_TYPES:
        raise HTTPException(415, f"Unsupported file type: {media_type}")
    data = file.file.read(MAX_BYTES + 1)
    check_file(media_type, data)
    if not gemini.ready():
        raise HTTPException(503, gemini.NO_KEY)
    if _count(db, f"read {user.id}") >= READ_LIMIT:
        raise HTTPException(429, f"That is a lot of bills. Wait {WINDOW_MINUTES} minutes, then go on.")
    _record(db, f"read {user.id}")
    home = user.currency
    db.close()  # gives the connection back while Gemini reads
    try:
        read = extract_receipt(data, media_type)
        return {**read, "currency": read["currency"] or home}
    except ExtractionError as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        problem = gemini.problem(e)
        if not problem:
            raise
        log.warning("Reading a bill failed: %s", e)
        raise HTTPException(*problem)


mimetypes.add_type("application/manifest+json", ".webmanifest")  # not known to Windows

# Serve the static frontend at / (mounted last so /api routes win).
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True, check_dir=False), name="frontend")
if not FRONTEND_DIR.is_dir():  # on Vercel, which finds the line above when building and then serves the files itself
    # (only while app.user_middleware is empty; see the top of middleware.py)
    app.router.routes.pop()
