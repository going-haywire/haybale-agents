"""A fake OpenAI-compatible server for the LLM tests: no network beyond loopback, no model.

The test sets what it answers::

    server.reply = ["Hello. ", "World."]          # streamed in these pieces
    server.reply = Reply(status=401, body={...})  # an error answer
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class Reply:
    """One answer of the fake server."""

    pieces: list[str] = field(default_factory=lambda: ["Hello"])
    """The text, in the pieces a stream sends."""
    finish_reason: str = "stop"
    status: int = 200
    body: Any = None
    """An answer other than chat chunks: sent as JSON with ``status``."""
    stream: bool | None = None
    """``False`` answers in one piece whatever the request asks; ``None`` follows the request."""
    delay_s: float = 0.0
    """Waited before each piece (and before the headers)."""
    error_mid_stream: Any = None
    """An ``error`` object sent after the pieces, instead of the end."""
    thinking: list[str] = field(default_factory=list)
    """Reasoning sent before the text, in these pieces."""
    thinking_key: str = "reasoning_content"
    """The name the reasoning goes by: ``reasoning_content``, or ``reasoning`` (Ollama, OpenRouter)."""
    usage: dict[str, Any] | None = None
    """An OpenAI ``usage`` object: in a last chunk of its own when the request asks for it
    (``stream_options.include_usage``), or in the whole answer."""


class FakeOpenAI:
    """A threading HTTP server on 127.0.0.1 serving ``/v1/chat/completions``, ``/v1/embeddings`` and ``/v1/models``."""

    def __init__(self) -> None:
        self.reply: Reply | list[str] = Reply()
        self.models = ["fake-model", "other-model"]
        self.vector: Any = [0.25, -0.5, 1.0]
        """What ``/v1/embeddings`` answers as the text's embedding (unless ``reply`` is an error)."""
        self.requests: list[dict[str, Any]] = []
        self.refuse: set[str] = set()
        """Request fields the server refuses with HTTP 400, naming the field, as OpenAI does."""
        self.native: dict[str, Any] = {}
        """A server's own API beside ``/v1``: ``"POST /api/show"`` → the JSON it answers."""
        self.release = threading.Event()
        """Set to end a reply that waits (``delay_s``) at once."""
        handler = _handler(self)
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def current(self) -> Reply:
        reply = self.reply
        return Reply(pieces=list(reply)) if isinstance(reply, list) else reply

    def start(self) -> FakeOpenAI:
        self._thread.start()
        return self

    def stop(self) -> None:
        self.release.set()
        self._server.shutdown()
        self._server.server_close()


def _handler(fake: FakeOpenAI) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: Any) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802
            fake.requests.append({"method": "GET", "path": self.path, "headers": dict(self.headers)})
            reply = fake.current()
            if f"GET {self.path}" in fake.native:
                self._json(200, fake.native[f"GET {self.path}"])
            elif self.path != "/v1/models":
                self._json(404, {"error": {"message": f"no route {self.path}"}})
            elif reply.status != 200:
                self._json(reply.status, reply.body)
            else:
                self._json(
                    200, {"object": "list", "data": [{"id": m, "object": "model"} for m in fake.models]}
                )

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            fake.requests.append(
                {"method": "POST", "path": self.path, "headers": dict(self.headers), "body": body}
            )
            reply = fake.current()
            if f"POST {self.path}" in fake.native:
                self._json(200, fake.native[f"POST {self.path}"])
                return
            if self.path == "/v1/embeddings":
                if reply.status != 200 or reply.body is not None:
                    self._json(reply.status, reply.body)
                else:
                    self._json(200, {"object": "list", "data": [{"index": 0, "embedding": fake.vector}]})
                return
            if self.path != "/v1/chat/completions":
                self._json(404, {"error": {"message": f"no route {self.path}"}})
                return
            self._wait(reply.delay_s)
            refused = sorted(fake.refuse & set(body))
            if refused:
                message = f"Unrecognized request argument supplied: {refused[0]}"
                self._json(400, {"error": {"message": message, "type": "invalid_request_error"}})
                return
            if reply.status != 200 or reply.body is not None:
                self._json(reply.status, reply.body)
                return
            stream = body.get("stream", False) if reply.stream is None else reply.stream
            if not stream:
                message: dict[str, Any] = {"role": "assistant", "content": "".join(reply.pieces)}
                if reply.thinking:
                    message[reply.thinking_key] = "".join(reply.thinking)
                whole: dict[str, Any] = {
                    "choices": [{"index": 0, "message": message, "finish_reason": reply.finish_reason}]
                }
                if reply.usage is not None:
                    whole["usage"] = reply.usage
                self._json(200, whole)
                return
            with_usage = bool((body.get("stream_options") or {}).get("include_usage"))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                for event in _events(reply, with_usage):
                    if event is None:
                        self._wait(reply.delay_s)
                        continue
                    self.wfile.write(f"data: {event}\n\n".encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            self.close_connection = True

        def _wait(self, seconds: float) -> None:
            if seconds > 0:
                fake.release.wait(seconds)

        def _json(self, status: int, payload: Any) -> None:
            data = (
                json.dumps(payload).encode()
                if not isinstance(payload, bytes | str)
                else (payload.encode() if isinstance(payload, str) else payload)
            )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def _events(reply: Reply, with_usage: bool = False) -> Iterator[str | None]:
    """The stream's ``data:`` payloads; ``None`` marks where to wait ``delay_s``."""
    yield json.dumps({"choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]})
    for thought in reply.thinking:
        delta = {"content": None, reply.thinking_key: thought}
        yield json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
    for piece in reply.pieces:
        yield None
        yield json.dumps({"choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]})
    if reply.error_mid_stream is not None:
        yield json.dumps({"error": reply.error_mid_stream})
        return
    yield json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": reply.finish_reason}]})
    if with_usage and reply.usage is not None:
        yield json.dumps({"choices": [], "usage": reply.usage})
    yield "[DONE]"


def wait_for(condition: Any, timeout: float = 5.0) -> bool:
    """Return once ``condition()`` is true, or ``False`` after ``timeout`` seconds."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())
