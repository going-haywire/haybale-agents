"""The seam between the LLM nodes and what answers them.

A node names a profile; :func:`open_backend` resolves the name on this machine and
returns a :class:`TextBackend`. A node never knows which kind it got:

- an **LLM endpoint** (``llm.endpoints``), answered over HTTP by
  :class:`~haybale_agents.llm.client.HttpEndpointBackend`;
- a **sandboxed agent profile** (``chat.profiles``), started over ACP with no MCP
  servers and its own tools locked by its recipe, by
  :class:`~haybale_agents.llm.agent_backend.AgentBackend`: so a Claude Code or Codex
  subscription answers a node.

Endpoints and agents share one name space, so a name means one thing. A name this
machine lacks, or an agent that is Open, is an error, never a fallback to another.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from haybale_agents.chat import profiles
from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm.endpoints import endpoints_from

ADD_HINT = "add it in the Agents editor (an LLM endpoint, or a sandboxed agent)"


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
    notes: tuple[str, ...] = ()
    """What the node should show on its card about this answer, beside a cut-off."""

    @property
    def cut_off(self) -> bool:
        """Return whether the answer ended at the token limit."""
        return self.finish_reason == "length"


class LlmError(RuntimeError):
    """A call failed; the message says why, in words a node error can show."""


class EndpointMissing(LlmError):
    """No LLM endpoint or agent profile of that name on this machine."""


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
    """Return the backend of profile ``name`` on this machine: an LLM endpoint or a sandboxed agent.

    Raises:
        EndpointMissing: No endpoint or agent has that name; never a fallback to another.
        LlmError: The profiles file has an error, or the agent of that name is Open.
    """
    from haybale_agents.llm.agent_backend import AgentBackend
    from haybale_agents.llm.client import HttpEndpointBackend

    path = path if path is not None else profiles.profiles_path()
    try:
        data = profiles.load_data(path)
        agents = profiles.agents_from(data, path)
        endpoints = endpoints_from(data, path)
    except ProfileError as exc:
        raise LlmError(f"the profiles file has an error: {exc}") from exc
    for endpoint in endpoints:
        if endpoint.name == name:
            return HttpEndpointBackend(endpoint)
    for agent in agents:
        if agent.name == name:
            return AgentBackend(agent)
    raise EndpointMissing(f"no LLM endpoint or agent named {name!r} on this machine: {ADD_HINT}")
