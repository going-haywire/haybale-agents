"""The HTTP client of an LLM endpoint: OpenAI-compatible chat completions, streamed, and embeddings.

Standard library only (``http.client``). The request runs on a reader thread of its
own; the caller's thread waits for its pieces and checks ``cancel`` four times a
second, so a stopping graph ends the call at once (the socket is shut down under the
reader). The socket timeout is the endpoint's ``timeout_s``: no answer, or no new text
while streaming, for that long fails the call.

Ollama (``/v1``), llama-server, LM Studio, vLLM and the hosted OpenAI-compatible APIs
all take this request, a *Schema* included as ``response_format`` (``json_schema``). A
server that ignores ``stream`` and answers in one piece works too.

Each call asks for the token counts (``stream_options.include_usage``); a server that
refuses that option is asked again once without it. The model's reasoning, where the
server gives it out (``reasoning_content``, or ``reasoning`` on Ollama and OpenRouter),
is kept apart from the answer.
"""

from __future__ import annotations

import http.client
import json
import os
import queue
import socket
import ssl
import threading
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

from haybale_agents.llm.backend import Cancelled, LlmError, Refused, TextRequest, TextResult
from haybale_agents.llm.endpoints import LlmEndpoint

CANCEL_POLL_S = 0.25
ERROR_BODY_MAX = 64 * 1024
USER_AGENT = "haybale-agents"
USAGE_OPTION = {"include_usage": True}
"""``stream_options``: the last chunk of a stream carries the token counts."""

_DONE = object()


class HttpEndpointBackend:
    """Answers requests through one LLM endpoint."""

    def __init__(self, endpoint: LlmEndpoint, environ: Mapping[str, str] | None = None) -> None:
        self.endpoint = endpoint
        self._environ = environ if environ is not None else os.environ

    @property
    def identity(self) -> tuple[str, ...]:
        return ("endpoint", self.endpoint.base_url, self.endpoint.model)

    def complete(
        self,
        request: TextRequest,
        *,
        cancel: threading.Event | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> TextResult:
        body: dict[str, Any] = {
            "model": self.endpoint.model,
            "messages": _messages(request),
            "stream": True,
        }
        for name in ("temperature", "top_p", "max_tokens", "seed", "reasoning_effort"):
            value = getattr(request, name)
            if value is not None:
                body[name] = value
        if request.stop:
            body["stop"] = list(request.stop)
        if request.schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": request.schema},
            }
        headers = self._headers()
        try:
            return self._complete(headers, {**body, "stream_options": USAGE_OPTION}, cancel, on_text)
        except Refused as exc:
            if "stream_options" not in exc.reason and "include_usage" not in exc.reason:
                raise
        return self._complete(headers, body, cancel, on_text)

    def _complete(
        self,
        headers: dict[str, str],
        body: dict[str, Any],
        cancel: threading.Event | None,
        on_text: Callable[[str], None] | None,
    ) -> TextResult:
        call = _Call(self.endpoint, headers, "POST", "/chat/completions", body)
        parts: list[str] = []
        thinking: list[str] = []
        usage: dict[str, int] = {}
        finish: str | None = None
        for kind, value in call.run(cancel):
            if kind == "text":
                parts.append(value)
                if on_text is not None:
                    on_text(value)
            elif kind == "thinking":
                thinking.append(value)
            elif kind == "usage":
                usage = value
            elif kind == "finish":
                finish = value
        return TextResult("".join(parts), finish, thinking="".join(thinking), usage=usage)

    def embed(self, text: str, cancel: threading.Event | None = None) -> list[float]:
        """Return the embedding vector of ``text`` (``POST /embeddings``) from the endpoint's model.

        Raises:
            Cancelled: ``cancel`` was set.
            Refused: The server refused the request as wrong (HTTP 400 or 422): perhaps its
                model does not embed.
            LlmError: The call failed, or the answer holds no vector.
        """
        body = {"model": self.endpoint.model, "input": text}
        call = _Call(self.endpoint, self._headers(), "POST", "/embeddings", body, embedding=True)
        vectors = [value for kind, value in call.run(cancel) if kind == "vector"]
        if not vectors:
            raise LlmError(f"{self.endpoint.name}: the answer holds no embedding")
        return vectors[0]

    def list_models(self, cancel: threading.Event | None = None) -> list[str]:
        """Return the model names the server lists (``GET /models``); it costs no tokens.

        Raises:
            Cancelled: ``cancel`` was set.
            LlmError: The server cannot be reached or answered with an error.
        """
        call = _Call(self.endpoint, self._headers(), "GET", "/models", None)
        return [value for kind, value in call.run(cancel) if kind == "model"]

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json"}
        headers["User-Agent"] = USER_AGENT
        name = self.endpoint.key_env
        if name:
            key = self._environ.get(name, "")
            if not key:
                raise LlmError(
                    f"{self.endpoint.name}: the key variable {name} is not set in the studio's environment"
                )
            headers["Authorization"] = f"Bearer {key}"
        return headers


def _messages(request: TextRequest) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if request.system.strip():
        messages.append({"role": "system", "content": request.system})
    for turn in request.history:
        messages.append({"role": "user", "content": turn.asked})
        messages.append({"role": "assistant", "content": turn.answer})
    if request.image is None:
        messages.append({"role": "user", "content": request.prompt})
    else:
        content = [
            {"type": "text", "text": request.prompt},
            {"type": "image_url", "image_url": {"url": request.image.data_url}},
        ]
        messages.append({"role": "user", "content": content})
    return messages


class _Call:
    """One HTTP exchange on a reader thread, yielding ``(kind, value)`` events to the caller."""

    def __init__(
        self,
        endpoint: LlmEndpoint,
        headers: dict[str, str],
        method: str,
        path: str,
        body: dict[str, Any] | None,
        *,
        embedding: bool = False,
    ) -> None:
        self.endpoint = endpoint
        self.embedding = embedding
        """The answer is an embeddings list, not a chat completion."""
        self.headers = headers
        self.method = method
        parts = urlsplit(endpoint.base_url)
        self.scheme = parts.scheme
        self.host = parts.hostname or ""
        self.port = parts.port
        self.path = (parts.path.rstrip("/") or "") + path
        self.url = f"{endpoint.base_url}{path}"
        self.body = json.dumps(body).encode("utf-8") if body is not None else None
        self._events: queue.Queue[Any] = queue.Queue()
        self._conn: http.client.HTTPConnection | None = None
        self._lock = threading.Lock()
        self._cancelled = False

    def run(self, cancel: threading.Event | None):
        """Yield the call's events on the caller's thread until it ends.

        Raises:
            Cancelled: ``cancel`` was set.
            LlmError: The call failed.
        """
        reader = threading.Thread(target=self._read, name=f"llm-{self.endpoint.name}", daemon=True)
        reader.start()
        try:
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled(f"{self.endpoint.name}: cancelled")
                try:
                    event = self._events.get(timeout=CANCEL_POLL_S)
                except queue.Empty:
                    continue
                if event is _DONE:
                    return
                if isinstance(event, BaseException):
                    raise event
                yield event
        finally:
            self._abort()

    def _abort(self) -> None:
        """Shut the socket down under the reader, if it still reads."""
        with self._lock:
            self._cancelled = True
            conn = self._conn
        if conn is not None and conn.sock is not None:
            try:
                conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()

    def _connection(self) -> http.client.HTTPConnection:
        timeout = self.endpoint.timeout_s
        if self.scheme == "https":
            return http.client.HTTPSConnection(
                self.host, self.port, timeout=timeout, context=ssl.create_default_context()
            )
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout)

    def _read(self) -> None:
        put = self._events.put
        try:
            conn = self._connection()
            with self._lock:
                if self._cancelled:
                    return
                self._conn = conn
            conn.request(self.method, self.path, body=self.body, headers=self.headers)
            response = conn.getresponse()
            if response.status != 200:
                message, reason = self._http_error(response)
                raise (Refused(message, reason) if response.status in (400, 422) else LlmError(message))
            kind = (response.getheader("Content-Type") or "").split(";")[0].strip().lower()
            if kind == "text/event-stream":
                self._read_stream(response)
            else:
                self._read_whole(response)
            put(_DONE)
        except LlmError as exc:
            put(exc)
        except Exception as exc:  # noqa: BLE001 — every failure reaches the caller as words
            with self._lock:
                cancelled = self._cancelled
            if not cancelled:
                put(LlmError(self._network_error(exc)))
        finally:
            with self._lock:
                conn_, self._conn = self._conn, None
            if conn_ is not None:
                conn_.close()

    def _read_stream(self, response: http.client.HTTPResponse) -> None:
        """Read server-sent events: ``data: {chunk}`` lines, ended by ``data: [DONE]``."""
        data: list[str] = []
        while True:
            raw = response.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line.startswith("data:"):
                data.append(line[5:].lstrip(" "))
                continue
            if line or not data:
                continue  # a comment, an event name, or a keep-alive
            payload, data = "\n".join(data), []
            if payload.strip() == "[DONE]":
                return
            self._event(self._json(payload), streamed=True)
        if data and "\n".join(data).strip() != "[DONE]":
            self._event(self._json("\n".join(data)), streamed=True)

    def _read_whole(self, response: http.client.HTTPResponse) -> None:
        self._event(self._json(response.read().decode("utf-8", errors="replace")), streamed=False)

    def _json(self, text: str) -> Any:
        try:
            return json.loads(text)
        except ValueError as exc:
            raise LlmError(f"{self.endpoint.name}: {self.url} answered something that is not JSON") from exc

    def _event(self, message: Any, *, streamed: bool) -> None:
        """Turn one JSON message into events: text pieces, the finish reason, model names."""
        put = self._events.put
        if not isinstance(message, dict):
            raise LlmError(f"{self.endpoint.name}: {self.url} answered an unexpected message")
        error = message.get("error")
        if error:
            raise LlmError(f"{self.endpoint.name}: the model reports an error: {_error_text(error)}")
        if self.method == "GET":
            for model in message.get("data") or []:
                if isinstance(model, dict) and isinstance(model.get("id"), str):
                    put(("model", model["id"]))
            return
        if self.embedding:
            put(("vector", self._vector(message)))
            return
        usage = usage_of(message.get("usage"))
        if usage:
            put(("usage", usage))
        choices = message.get("choices")
        if not isinstance(choices, list):
            raise LlmError(f"{self.endpoint.name}: the answer has no choices")
        if not choices:
            return  # a usage-only chunk at the end of a stream
        choice = choices[0] if isinstance(choices[0], dict) else {}
        part = choice.get("delta" if streamed else "message") or {}
        if not isinstance(part, dict):
            part = {}
        thought = part.get("reasoning_content") or part.get("reasoning")
        if isinstance(thought, str) and thought:
            put(("thinking", thought))
        text = part.get("content")
        if isinstance(text, str) and text:
            put(("text", text))
        finish = choice.get("finish_reason")
        if isinstance(finish, str):
            put(("finish", finish))

    def _vector(self, message: dict[str, Any]) -> list[float]:
        """Return the first vector of an embeddings answer: ``{"data": [{"embedding": [...]}]}``."""
        data = message.get("data")
        item = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
        vector = item.get("embedding")
        if (
            not isinstance(vector, list)
            or not vector
            or not all(isinstance(x, int | float) and not isinstance(x, bool) for x in vector)
        ):
            raise LlmError(f"{self.endpoint.name}: {self.url} answered no embedding of numbers")
        return [float(x) for x in vector]

    def _http_error(self, response: http.client.HTTPResponse) -> tuple[str, str]:
        """Return an error answer in words, and the server's own message (or the status)."""
        try:
            raw = response.read(ERROR_BODY_MAX).decode("utf-8", errors="replace")
        except OSError:
            raw = ""
        detail = ""
        try:
            parsed = json.loads(raw)
        except ValueError:
            detail = raw.strip().splitlines()[0][:300] if raw.strip() else ""
        else:
            if isinstance(parsed, dict):
                detail = _error_text(
                    parsed.get("error") or parsed.get("detail") or parsed.get("message") or ""
                )
        reason = f"HTTP {response.status} {response.reason}".strip()
        message = f"{self.endpoint.name}: {self.url} answered {reason}" + (f": {detail}" if detail else "")
        return message, detail or reason

    def _network_error(self, exc: Exception) -> str:
        where = self.endpoint.name
        if isinstance(exc, TimeoutError | socket.timeout):
            return f"{where}: no answer from {self.url} within {self.endpoint.timeout_s:g} s"
        if isinstance(exc, ConnectionRefusedError):
            return f"{where}: cannot reach {self.endpoint.base_url}: connection refused (is the server running?)"
        if isinstance(exc, socket.gaierror):
            return f"{where}: cannot find the host {self.host!r}"
        if isinstance(exc, ssl.SSLError):
            return f"{where}: the TLS connection to {self.host} failed: {exc}"
        if isinstance(exc, http.client.HTTPException | ConnectionError):
            return (
                f"{where}: the connection to {self.endpoint.base_url} broke off: {exc or type(exc).__name__}"
            )
        return f"{where}: the call to {self.url} failed: {exc or type(exc).__name__}"


def usage_of(usage: Any) -> dict[str, int]:
    """Return an OpenAI-style ``usage`` object as ``prompt``, ``completion``, ``total`` and
    ``reasoning`` counts, leaving out what it lacks; empty for anything else."""
    if not isinstance(usage, dict):
        return {}
    details = usage.get("completion_tokens_details")
    counts = {
        "prompt": usage.get("prompt_tokens"),
        "completion": usage.get("completion_tokens"),
        "total": usage.get("total_tokens"),
        "reasoning": details.get("reasoning_tokens") if isinstance(details, dict) else None,
    }
    return {k: v for k, v in counts.items() if isinstance(v, int) and not isinstance(v, bool)}


def _error_text(error: Any) -> str:
    """Return an OpenAI-style error object, or a plain one, as one line."""
    if isinstance(error, dict):
        text = error.get("message") or error.get("detail") or json.dumps(error)
    else:
        text = str(error)
    return " ".join(str(text).split())[:500]
