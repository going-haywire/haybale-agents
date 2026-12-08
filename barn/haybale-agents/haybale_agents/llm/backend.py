"""The seam between the LLM nodes and what answers them.

A node names a profile; :func:`open_backend` resolves the name on this machine and
returns a :class:`TextBackend`. A node never knows which kind it got:

- an **LLM endpoint** (``llm.endpoints``), answered over HTTP by
  :class:`~haybale_agents.llm.client.HttpEndpointBackend`;
- an **agent program** endpoint, started over ACP with no MCP servers and its own tools
  locked by its recipe, by :class:`~haybale_agents.llm.agent_backend.AgentBackend`: so a
  Claude Code or Codex subscription answers a node.

A chat agent never answers a node. A name this machine lacks is an error, never a
fallback to another endpoint.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from haybale_agents.chat import profiles
from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm.endpoints import LlmEndpoint, endpoints_from
from haybale_agents.llm.images import EncodedImage

ADD_HINT = "add it under LLM endpoints in the Agents editor"


@dataclass(frozen=True)
class Turn:
    """One earlier turn of a conversation: what was asked, and what came back."""

    prompt: str
    answer: str
    image: bool = False
    """Whether the prompt came with a picture. An earlier picture is never sent again: the
    turn says ``[image]`` in its place."""

    @property
    def asked(self) -> str:
        """Return the prompt as an earlier turn carries it: ``[image]`` where a picture was."""
        return f"{self.prompt}\n[image]" if self.image else self.prompt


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
    top_p: float | None = None
    """Nucleus sampling: only the likeliest words that add up to this share; ``None`` leaves the
    server's default."""
    seed: int | None = None
    """Asks a server that honours it for the same answer to the same request; ``None`` sends none."""
    stop: tuple[str, ...] | None = None
    """Where the answer ends: the model stops before any of these; ``None`` sends none."""
    reasoning_effort: str | None = None
    """How hard a reasoning model thinks (``low``, ``medium``, ``high``, …); ``None`` leaves the
    server's default."""
    schema: dict[str, Any] | None = None
    """A JSON schema of an object the answer must fit (``llm.structured``); ``None`` asks for text."""
    image: EncodedImage | None = None
    """A picture the model looks at with the prompt (``llm.images``); ``None`` sends text only."""
    history: tuple[Turn, ...] = ()
    """The conversation's earlier turns, oldest first (LLM Conversation); empty for a single question."""


@dataclass(frozen=True)
class TextResult:
    """The whole answer."""

    text: str
    finish_reason: str | None = None
    """Why the model stopped, as the server says: ``stop``, ``length`` (cut off), …"""
    notes: tuple[str, ...] = ()
    """What the node should show on its card about this answer, beside a cut-off."""
    thinking: str = ""
    """The model's reasoning before the answer, where it gives it out; empty otherwise."""
    usage: dict[str, int] = field(default_factory=dict)
    """The tokens the call took, as the server counts them (``prompt``, ``completion``,
    ``total``, ``reasoning``); empty when it gives no count."""

    @property
    def cut_off(self) -> bool:
        """Return whether the answer ended at the token limit."""
        return self.finish_reason == "length"


class LlmError(RuntimeError):
    """A call failed; the message says why, in words a node error can show."""


class Refused(LlmError):
    """The server refused the request as wrong (HTTP 400 or 422): perhaps a setting it does not take."""

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.reason = reason
        """The server's own words, or the status when it gave none."""


class EndpointMissing(LlmError):
    """No LLM endpoint of that name on this machine."""


class Cancelled(LlmError):
    """The call was cancelled: the graph is stopping."""


class TextBackend(Protocol):
    """Answers a :class:`TextRequest`; one call at a time per caller, from any thread."""

    @property
    def endpoint(self) -> LlmEndpoint:
        """The endpoint it answers for: its features decide what a node sends."""
        ...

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
            Refused: The server refused the request as wrong.
            LlmError: The call failed; the message says why.
        """
        ...


def open_backend(name: str, path: Path | None = None) -> TextBackend:
    """Return the backend of LLM endpoint ``name`` on this machine: a server or an agent program.

    Raises:
        EndpointMissing: No endpoint has that name; never a fallback to another. A chat
            agent of that name is not one: the message says so.
        LlmError: The profiles file has an error.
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
            return AgentBackend(endpoint) if endpoint.is_agent else HttpEndpointBackend(endpoint)
    if any(agent.name == name for agent in agents):
        raise EndpointMissing(
            f"{name!r} is a chat agent, not an LLM endpoint: a chat agent never answers a node. To "
            f"use its program, {ADD_HINT}, as an agent program"
        )
    raise EndpointMissing(f"no LLM endpoint named {name!r} on this machine: {ADD_HINT}")
