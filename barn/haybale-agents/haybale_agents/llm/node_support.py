"""What Ask LLM and Stream LLM share: the call settings, the endpoint and agent picker, and the call."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from haywire.api import (
    FLOAT,
    INT,
    OPTIONAL,
    STRING,
    ExecutionContext,
    MenuWidget,
    NodeSettings,
    NodeWarning,
    ProgressSettings,
    Promotable,
    progress_field,
    setting,
)

from haybale_agents.chat.profiles import ProfileError, agents_from, load_data, profiles_path
from haybale_agents.llm.agent_backend import serves_nodes
from haybale_agents.llm.backend import ADD_HINT, TextBackend, TextRequest, TextResult, open_backend
from haybale_agents.llm.endpoints import endpoints_from

KIND = "llm"
"""Warning kind of the notes the LLM nodes put on their card."""

PROGRESS_INTERVAL_S = 0.5


def endpoint_options(bag: Any = None) -> list[str]:
    """Return the names a node may pick on this machine: its LLM endpoints, then its sandboxed agents.

    A broken profiles file offers none.
    """
    path = profiles_path()
    try:
        data = load_data(path)
        agents = agents_from(data, path)
        endpoints = endpoints_from(data, path)
    except ProfileError:
        return []
    return [endpoint.name for endpoint in endpoints] + [
        agent.name for agent in agents if serves_nodes(agent)
    ]


class LlmCallSettings(NodeSettings):
    """Which endpoint or agent answers, and how."""

    endpoint = setting[STRING](
        "",
        label="Endpoint",
        description=(
            "The LLM endpoint or sandboxed agent that answers, by its name in the Agents editor; "
            "resolved on each machine, so a graph from another machine keeps the name"
        ),
        widget=MenuWidget.config(properties={"options": endpoint_options, "new_value_mode": "add-unique"}),
        promotable=Promotable.CONFIG,
    )
    temperature = setting[OPTIONAL[FLOAT]](
        None,
        min=0.0,
        max=2.0,
        label="Temperature",
        description="How freely the model picks its words; none leaves the server's default",
    )
    max_tokens = setting[OPTIONAL[INT]](
        None,
        min=1,
        max=1_000_000,
        label="Max tokens",
        description="The longest answer, in tokens; none leaves the server's default",
    )


class LlmProgress(ProgressSettings):
    """How much of the answer has arrived."""

    main = progress_field("Answer")


def request_of(settings: Any, prompt: str, system: str) -> TextRequest:
    """Return the request a node's settings and inlets make."""
    return TextRequest(
        prompt=prompt,
        system=system or "",
        temperature=settings.temperature,
        max_tokens=settings.max_tokens,
    )


def endpoint_name(settings: Any) -> str:
    """Return the picked endpoint's name.

    Raises:
        ValueError: None is picked.
    """
    name = str(settings.endpoint or "").strip()
    if not name:
        raise ValueError(f"pick an LLM endpoint or agent in the node's settings, or {ADD_HINT}")
    return name


def call(
    node: Any,
    context: ExecutionContext,
    name: str,
    request: TextRequest,
    on_text: Callable[[str], None] | None = None,
    backend: TextBackend | None = None,
) -> TextResult:
    """Answer ``request`` through endpoint or agent ``name`` with ``node``'s progress bar and warnings.

    Raises:
        Cancelled: The graph is stopping.
        LlmError: The endpoint or agent is missing or the call failed; the node shows why.
    """
    backend = backend if backend is not None else open_backend(name)
    received = 0
    shown = 0.0

    with node.progress.busy("main", f"asking {name}") as span:

        def take(piece: str) -> None:
            nonlocal received, shown
            received += len(piece)
            now = time.monotonic()
            if now - shown >= PROGRESS_INTERVAL_S:
                shown = now
                span.step(None, f"{received} characters")
            if on_text is not None:
                on_text(piece)

        result = backend.complete(request, cancel=getattr(context, "cancel", None), on_text=take)
    notes = [NodeWarning(note, source_version=None, kind=KIND) for note in result.notes]
    if result.cut_off:
        notes.append(NodeWarning("The answer was cut off at Max tokens", source_version=None, kind=KIND))
    node.wrapper.replace_warnings(KIND, notes)
    return result
