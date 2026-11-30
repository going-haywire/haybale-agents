"""The seam between the LLM nodes and what answers them.

A node names a profile; :func:`open_backend` resolves the name on this machine and
returns a :class:`TextBackend`. A node never knows which kind it got.

S4 has one kind: an LLM endpoint (``llm.endpoints``), answered over HTTP by
:class:`~haybale_agents.llm.client.HttpEndpointBackend`. S5 adds the second: an
agent profile marked for node use, started over ACP with no MCP servers and its own
tools locked, so a Claude or Codex subscription answers a node. It plugs in here,
in :func:`open_backend`, as another class with the same ``complete``; the nodes,
their ports and the graphs that use them stay as they are. Its ``on_text`` is fed
from the agent's streamed message chunks, its ``cancel`` sends ``session/cancel``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm.endpoints import load_endpoints

ADD_HINT = "add it in the Agents editor (LLM endpoints)"


@dataclass(frozen=True)
class TextRequest:
    """What a node asks: a prompt, and how to answer it."""

    prompt: str
    system: str = ""
    """Instructions the model reads before the prompt; empty sends none."""
    temperature: float | None = None
    """``None`` leaves the server's default."""
    max_tokens: int | None = None
    """``None`` leaves the server's default."""


@dataclass(frozen=True)
class TextResult:
    """The whole answer."""

    text: str
    finish_reason: str | None = None
    """Why the model stopped, as the server says: ``stop``, ``length`` (cut off), …"""

    @property
    def cut_off(self) -> bool:
        """Return whether the answer ended at the token limit."""
        return self.finish_reason == "length"


class LlmError(RuntimeError):
    """A call failed; the message says why, in words a node error can show."""


class EndpointMissing(LlmError):
    """No profile of that name on this machine."""


class Cancelled(LlmError):
    """The call was cancelled: the graph is stopping."""


class TextBackend(Protocol):
    """Answers a :class:`TextRequest`; one call at a time per caller, from any thread."""

    @property
    def identity(self) -> tuple[str, ...]:
        """What decides the answer besides the request (server, model): part of a node's cache key."""
        ...

    def complete(
        self,
        request: TextRequest,
        *,
        cancel: threading.Event | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> TextResult:
        """Answer ``request``, giving each new piece of text to ``on_text`` as it arrives.

        ``on_text`` is called on the caller's thread. Once ``cancel`` is set the call ends
        within about a second.

        Raises:
            Cancelled: ``cancel`` was set.
            LlmError: The call failed; the message says why.
        """
        ...


def open_backend(name: str, path: Path | None = None) -> TextBackend:
    """Return the backend of profile ``name`` on this machine.

    Raises:
        EndpointMissing: No LLM endpoint has that name; never a fallback to another.
        LlmError: The profiles file has an error.
    """
    from haybale_agents.llm.client import HttpEndpointBackend

    try:
        endpoints = load_endpoints(path)
    except ProfileError as exc:
        raise LlmError(f"the profiles file has an error: {exc}") from exc
    for endpoint in endpoints:
        if endpoint.name == name:
            return HttpEndpointBackend(endpoint)
    # S5: an agent profile marked for node use resolves here, before the error.
    raise EndpointMissing(f"no LLM endpoint named {name!r} on this machine: {ADD_HINT}")
