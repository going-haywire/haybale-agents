"""What Ask LLM and Stream LLM share: the call settings, the endpoint picker, and the call."""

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
    TextWidget,
    progress_field,
    setting,
)

from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm.backend import (
    ADD_HINT,
    LlmError,
    Refused,
    TextBackend,
    TextRequest,
    TextResult,
    open_backend,
)
from haybale_agents.llm.capabilities import check_request, refusal_text
from haybale_agents.llm.endpoints import load_endpoints

KIND = "llm"
"""Warning kind of the notes the LLM nodes put on their card."""

PROGRESS_INTERVAL_S = 0.5

PICK_WARNING = f"Pick an LLM endpoint in the node's settings, or {ADD_HINT}"


def endpoint_options(bag: Any = None) -> list[str]:
    """Return the names of this machine's LLM endpoints, servers and agent programs, for the picker.

    A broken file offers none.
    """
    try:
        return [endpoint.name for endpoint in load_endpoints()]
    except ProfileError:
        return []


class LlmCallSettings(NodeSettings):
    """Which endpoint answers, and how."""

    system = setting[STRING](
        "",
        label="System",
        description=(
            "Instructions the model reads before the prompt; promote it to an inlet to feed it from "
            "the graph, or to an outlet to pass it on"
        ),
        widget=TextWidget.config(),
    )

    endpoint = setting[STRING](
        "",
        label="Endpoint",
        description=(
            "The LLM endpoint that answers, a server or an agent program, by its name in the Agents "
            "editor; resolved on each machine, so a graph from another machine keeps the name"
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


def request_of(settings: Any, prompt: str) -> TextRequest:
    """Return the request a node's settings and its prompt make."""
    return TextRequest(
        prompt=prompt,
        system=str(settings.system or ""),
        temperature=settings.temperature,
        max_tokens=settings.max_tokens,
    )


def endpoint_name(node: Any) -> str | None:
    """Return the endpoint ``node``'s settings pick, or ``None`` with a warning on its card.

    Nothing picked is a step not taken yet, not a failure: the node asks nothing and says
    what to do.
    """
    name = str(node.settings.endpoint or "").strip()
    if not name:
        warn(node, PICK_WARNING)
        return None
    kept = [w for w in node.wrapper.state.warnings if w.kind == KIND and w.message != PICK_WARNING]
    if len(kept) != sum(1 for w in node.wrapper.state.warnings if w.kind == KIND):
        node.wrapper.replace_warnings(KIND, kept)  # picked now: a kept answer shows no stale hint
    return name


def warn(node: Any, message: str) -> None:
    """Show ``message`` as the node's only LLM warning (the next call replaces it)."""
    node.wrapper.replace_warnings(KIND, [NodeWarning(message, source_version=None, kind=KIND)])


def call(
    node: Any,
    context: ExecutionContext,
    name: str,
    request: TextRequest,
    on_text: Callable[[str], None] | None = None,
    backend: TextBackend | None = None,
) -> TextResult:
    """Answer ``request`` through endpoint ``name`` with ``node``'s progress bar and warnings.

    A setting the endpoint does not support is left out, with a warning on the card
    (``llm.capabilities``); the call still runs.

    Raises:
        Cancelled: The graph is stopping.
        LlmError: The endpoint is missing or the call failed; the node shows why. A refusal
            of a request that carried a setting of unknown support names that setting.
    """
    backend = backend if backend is not None else open_backend(name)
    checked = check_request(backend.endpoint, request)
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

        try:
            result = backend.complete(checked.request, cancel=getattr(context, "cancel", None), on_text=take)
        except Refused as exc:
            named = refusal_text(backend.endpoint, checked.unknown, exc.reason)
            if named is None:
                raise
            raise LlmError(named) from exc
    show(node, [*checked.warnings, *result_notes(result)])
    return result


def result_notes(result: TextResult) -> list[str]:
    """Return what the card says about an answer itself: the backend's notes and a cut-off."""
    notes = list(result.notes)
    if result.cut_off:
        notes.append("The answer was cut off at Max tokens")
    return notes


def show(node: Any, messages: list[str]) -> None:
    """Show ``messages`` as the node's LLM warnings, replacing the last call's."""
    node.wrapper.replace_warnings(KIND, [NodeWarning(m, source_version=None, kind=KIND) for m in messages])
