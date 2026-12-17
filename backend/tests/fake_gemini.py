"""A stand-in for Google Gemini that streams scripted answers, so the site can be tested through
the real library without a key. It never checks that a request is something Gemini would accept."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def text(v: str) -> dict:
    return {"type": "model_output", "content": v}


def call(name: str, /, **args) -> dict:
    return {"type": "function_call", "name": name, "arguments": args}


class FakeGemini:
    """replies holds one entry per request: a list of steps, a status code to fail with, or a
    (status, steps) pair; the status "hang" never answers. It can also be a function that gets
    the request and returns one."""

    def __init__(self, replies=(), port: int = 0):
        self.replies, self.requests, self.used = replies if callable(replies) else list(replies), [], 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                fake.requests.append(body)
                reply = fake.replies(body) if callable(fake.replies) else fake.replies.pop(0)
                if reply == "hang":
                    time.sleep(3)
                    reply = 500
                if isinstance(reply, int):
                    out = json.dumps({"error": {"code": "made_up", "message": "made up"}}).encode()
                    self.send_response(reply)
                    self.send_header("content-type", "application/json")
                else:
                    out = fake.sse(*reply if isinstance(reply, tuple) else (None, reply))
                    self.send_response(200)
                    self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(out)))
                self.end_headers()
                try:
                    self.wfile.write(out)
                except OSError:  # nobody is waiting any more
                    pass

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def sse(self, status: str | None, steps: list[dict]) -> bytes:
        status = status or ("requires_action" if any(s["type"] == "function_call" for s in steps) else "completed")
        events = [{"event_type": "interaction.created", "interaction": {"object": "interaction"}}]
        for n, s in enumerate(steps):
            if s["type"] == "function_call":
                self.used += 1
                start, delta = {**s, "id": f"call_{self.used}", "arguments": {}}, {"type": "arguments_delta", "arguments": json.dumps(s["arguments"])}
            elif s["type"] == "thought":
                start, delta = {"type": "thought"}, {"type": "thought_signature", "signature": s["signature"]}
            else:
                start, delta = {"type": "model_output"}, {"type": "text", "text": s["content"]}
            events += [{"event_type": "step.start", "index": n, "step": start}, {"event_type": "step.delta", "index": n, "delta": delta},
                       {"event_type": "step.stop", "index": n}]
        events.append({"event_type": "interaction.completed", "interaction": {"object": "interaction", "status": status}})
        return "".join(f"event: {e['event_type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
