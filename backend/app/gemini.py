"""Calls to Google Gemini, which reads the photos and powers Buddy, the chatbot.

GEMINI_API_KEY comes from backend/.env. Google is asked not to keep the requests
(store=False), so the whole conversation is sent each time.

Free models are often too busy, and each has its own free limit, so ask() moves on to the
next one in models() when one can't answer.
"""

import json
import logging
import os
import queue
import threading
import time
from collections.abc import Callable, Iterator

import httpx2
from dotenv import load_dotenv
from google import genai
from google.genai._interactions import APIConnectionError, APIError, APIStatusError, APITimeoutError

from .db import ENV_FILE
from .hosting import setting

# From most capable to fastest. The chat starts with the first; reading a bill starts with the last,
# which read all the sample bills correctly in about 2 seconds each.
MODELS = "gemini-4-hydrogen,gemini-3.6-flash,gemini-3.5-flash-lite"
FIRST, TIMEOUT = 12, 45  # seconds to wait for the first sign of an answer, and between parts of it
REST, LONG_REST = 60, 300  # seconds before a model that was busy, or never answered, is tried first again
WAIT = 8  # seconds before one more round when every model was busy
PATIENCE = 40  # no second round after this many seconds
NO_KEY = "The AI needs a free Gemini key. Get one at aistudio.google.com/apikey and add it to backend/.env as GEMINI_API_KEY."

log = logging.getLogger("uvicorn.error")
_client: genai.Client | None = None
_busy: dict[str, float] = {}  # model: when to try it first again


class GeminiError(Exception):
    """An answer that stopped half-way. Asking again may work."""


class TooSlow(GeminiError):
    pass


def _key() -> str:
    key = setting("GEMINI_API_KEY")
    return "" if key.startswith("your-") else key  # the line from .env.example, not filled in


def ready() -> bool:
    """Whether there is a key. It may still turn out to be wrong."""
    if not _client and not _key():
        load_dotenv(ENV_FILE)  # so a key added while the server runs works without a restart
    return bool(_client or _key())


def models() -> list[str]:
    return [m.strip() for m in (os.getenv("GEMINI_MODEL") or MODELS).split(",") if m.strip()]


def client() -> genai.Client:
    global _client
    if _client is None:
        # No retries in the library: ask() goes to another model instead, which is faster.
        _client = genai.Client(api_key=_key(), vertexai=False, http_options={"timeout": TIMEOUT * 1000, "retry_options": {"attempts": 1}})
    return _client


def _temporary(e: Exception) -> bool:
    """Whether another model could do better. 404 is a model that this key can't use."""
    return isinstance(e, (GeminiError, APIConnectionError)) or (isinstance(e, APIStatusError) and (e.status_code in (404, 408, 429) or e.status_code >= 500))


def problem(e: Exception) -> tuple[int, str] | None:
    """The status and message for an error from Gemini, or None for any other error."""
    if isinstance(e, (TooSlow, APITimeoutError)):
        return 503, "Google’s AI is very busy right now. Try again in a few minutes."
    if isinstance(e, GeminiError):
        return 502, "The AI stopped half-way through. Please try again."
    if isinstance(e, APIConnectionError):
        return 502, "Could not reach Google Gemini. Check the internet connection."
    if not isinstance(e, APIError):
        return None
    status = getattr(e, "status_code", None) or 500
    if status in (401, 403) or "api key" in str(e).lower():
        return 500, "Google did not accept the Gemini key. Check GEMINI_API_KEY in backend/.env."
    if status == 429:
        return 429, "The free limit of Google Gemini is used up for now. Try again in a minute. If that doesn’t help, today’s limit is reached and it works again tomorrow."
    if status >= 500:
        return 503, "Google’s AI is very busy right now. Try again in a few minutes."
    return 502, "Google Gemini could not handle that. Try again with fewer or smaller files."


def _events(model: str, body: dict) -> Iterator:
    """The events of one streamed answer. Read in a thread of its own, because the library's
    time limit doesn't stop a connection that stays open without sending anything."""
    events: queue.SimpleQueue = queue.SimpleQueue()

    def read() -> None:
        try:
            for e in client().interactions.create(model=model, store=False, stream=True, automatic_continuation=False, **body):
                events.put(e)
            events.put(None)
        except Exception as e:
            events.put(GeminiError(str(e)) if isinstance(e, httpx2.TransportError) else e)  # the connection broke

    threading.Thread(target=read, daemon=True).start()
    limit = FIRST
    while True:
        try:
            e = events.get(timeout=limit)
        except queue.Empty:
            raise TooSlow(f"no answer for {limit} seconds")
        if e is None:
            return
        if isinstance(e, Exception):
            raise e
        yield e
        limit = TIMEOUT


def _run(model: str, body: dict, on_text: Callable[[str], None], on_call: Callable[[str], None]) -> tuple[list[dict], str]:
    steps, arguments, status = {}, {}, None
    for e in _events(model, body):
        if e.event_type == "step.start":
            steps[e.index] = step = e.step.model_dump(mode="json", exclude_none=True)
            if step["type"] == "function_call":
                arguments[e.index] = ""
                on_call(step["name"])
        elif e.event_type == "step.delta":
            step, d = steps[e.index], e.delta
            if d.type == "text":
                parts = step.setdefault("content", [])
                if not parts or parts[-1]["type"] != "text":
                    parts.append({"type": "text", "text": ""})
                parts[-1]["text"] += d.text or ""
                if d.text:
                    on_text(d.text)
            elif d.type == "arguments_delta":
                arguments[e.index] += d.arguments or ""
            elif d.type == "thought_signature":
                step["signature"] = d.model_dump(mode="json")["signature"]
            elif d.type == "thought_summary" and d.content:
                step.setdefault("summary", []).append(d.content.model_dump(mode="json", exclude_none=True))
        elif e.event_type == "interaction.completed":
            status = e.interaction.status
        elif e.event_type == "error":
            raise GeminiError(e.error.message if e.error else "unknown error")
    for n, text in arguments.items():
        if text:
            try:
                steps[n]["arguments"] = json.loads(text)
            except ValueError:
                raise GeminiError("a tool call that isn't valid JSON")
        if not isinstance(steps[n].get("arguments"), dict):
            raise GeminiError("a tool call without arguments")
    if status not in ("completed", "requires_action", "incomplete"):
        raise GeminiError(f"ended with status {status}")
    return [steps[n] for n in sorted(steps)], status


def ask(steps: list[dict], system: str, *, level: str = "low", quick: bool = False, tools: list[dict] | None = None, schema: dict | None = None,
        on_text: Callable[[str], None] = lambda _: None, on_call: Callable[[str], None] = lambda _: None, on_again: Callable[[], None] = lambda: None) -> tuple[list[dict], str]:
    """Send the conversation and return Gemini's new steps and the final status.

    quick starts with the fastest model. on_again means that the text so far is void, because
    it stopped half-way. The steps must be sent back unchanged next time: they carry Gemini's reasoning."""
    body = {"input": steps, "system_instruction": system, "generation_config": {"thinking_level": level}}
    if tools:
        body["tools"] = tools
    if schema:
        body["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}
    said = False

    def text(v: str) -> None:
        nonlocal said
        said = True
        on_text(v)

    start = time.monotonic()
    for again in (True, False):
        order = sorted(models()[::-1] if quick else models(), key=lambda m: max(0, _busy.get(m, 0) - time.monotonic()))
        for n, model in enumerate(order):
            try:
                return _run(model, body, text, on_call)
            except (APIError, GeminiError) as e:
                failed = e
            if said:
                said = False
                on_again()
            if _temporary(failed):
                _busy[model] = time.monotonic() + (LONG_REST if isinstance(failed, TooSlow) else REST)
            give_up = n == len(order) - 1 and not (again and time.monotonic() - start < PATIENCE)
            if give_up or not _temporary(failed):
                raise failed
            log.info("%s could not answer (%s), trying another model", model, failed)
        time.sleep(WAIT)


def file_part(media_type: str, data: str) -> dict:
    """A photo or PDF for a user_input step. data is base64."""
    return {"type": "document" if media_type == "application/pdf" else "image", "mime_type": media_type, "data": data}


def text_of(steps: list[dict]) -> str:
    return "".join(p.get("text", "") for s in steps if s["type"] == "model_output" for p in s.get("content") or [])
