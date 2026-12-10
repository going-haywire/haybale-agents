"""What Ask LLM and Stream LLM share: the call settings, the endpoint picker, and the call."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from haywire.api import (
    BOOL,
    CHOICES,
    FLOAT,
    INT,
    OPTIONAL,
    STRING,
    ExecutionContext,
    LabelWidget,
    MenuWidget,
    NodeSettings,
    NodeWarning,
    ProgressSettings,
    Promotable,
    StoreStrategy,
    TextWidget,
    UiState,
    progress_field,
    setting,
)

from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm.agent_backend import PROGRAM_STOPPED, AgentBackend
from haybale_agents.llm.agent_program import PROGRAMS
from haybale_agents.llm.backend import (
    ADD_HINT,
    LlmError,
    Refused,
    TextBackend,
    TextRequest,
    TextResult,
    open_backend,
)
from haybale_agents.llm.capabilities import FEATURES, check_request, left_out_text, refusal_text
from haybale_agents.llm.endpoints import LlmEndpoint, load_endpoints
from haybale_agents.llm.images import encode_image
from haybale_agents.widgets.text_peek_widget import TextPeekWidget

KIND = "llm"
"""Warning kind of the notes the LLM nodes put on their card."""

FEATURES_KIND = "llm-features"
"""Warning kind of the settings the picked endpoint does not support; kept apart from
:data:`KIND`, since a setting change redraws them without a run."""

CHECKED_SETTINGS = frozenset({"endpoint", *(f.field for f in FEATURES if f.field)})
"""The settings whose change re-checks the node's settings against its endpoint."""

ANSWER_SETTINGS = frozenset({"usage", "thinking", "program"})
"""The settings the node writes itself, from each answer: their change asks nothing again."""

DEFAULT_EFFORT = "default"
"""*Reasoning effort*'s choice that sends none, so the server's default holds."""

EFFORTS = [DEFAULT_EFFORT, "none", "minimal", "low", "medium", "high"]

DEFAULT_IMAGE_SIZE = 1024
"""*Max image size*'s default, in pixels."""

IMAGE_PORT = "image"

USAGE_ORDER = ("prompt", "completion", "total", "reasoning")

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
    top_p = setting[OPTIONAL[FLOAT]](
        None,
        min=0.0,
        max=1.0,
        label="Top P",
        description=(
            "Picks only among the likeliest words that together reach this share (0.9: the top 90%); "
            "none leaves the server's default. Change this or Temperature, rarely both"
        ),
    )
    seed = setting[OPTIONAL[INT]](
        None,
        min=0,
        max=2**31 - 1,
        label="Seed",
        description=(
            "The same seed and request give the same answer, where the server honours it; none sends no seed"
        ),
    )
    stop = setting[STRING](
        "",
        label="Stop sequences",
        description=(
            "One per line: the answer ends before the first of them the model writes, which is left out; "
            "empty sends none"
        ),
        widget=TextWidget.config(),
    )
    reasoning_effort = setting[CHOICES](
        DEFAULT_EFFORT,
        label="Reasoning effort",
        description=(
            "How hard a reasoning model thinks before it answers: more takes longer and costs more tokens; "
            "default leaves the server's"
        ),
        widget_config={"options": EFFORTS},
    )
    use_image = setting[BOOL](
        False,
        label="Image input",
        description=(
            "Gives the node an Image inlet: the model looks at the picture with the prompt. Greyed out "
            "while the endpoint does not take images"
        ),
        promotable=Promotable.CONFIG,
    )
    max_image_size = setting[OPTIONAL[INT]](
        DEFAULT_IMAGE_SIZE,
        min=16,
        max=16_384,
        label="Max image size",
        description=(
            "The longest side of the picture sent, in pixels: a larger one is shrunk first. Models "
            "shrink large pictures themselves, so more costs upload time, not quality; none sends it "
            "as it is"
        ),
    )
    usage = setting[STRING](
        "",
        label="Usage",
        category="Answer",
        description=(
            "The tokens the last call took, as the server counts them: prompt=12 completion=80 total=92, "
            "and reasoning= where it gives it; empty when it gives no count (an agent program never "
            "does). Promote it to config to show it on the card, or to an outlet to read it in the graph"
        ),
        widget=LabelWidget.config(),
        promotable=Promotable.OUTLET | Promotable.CONFIG,
        store=StoreStrategy.NEVER,
    )
    thinking = setting[STRING](
        "",
        label="Thinking",
        category="Answer",
        description=(
            "The model's reasoning before its last answer, where the server or agent gives it out; "
            "empty otherwise. Promote it to config to show it on the card, or to an outlet to pass it on"
        ),
        widget=TextPeekWidget.config(properties={"title": "Thinking"}),
        promotable=Promotable.OUTLET | Promotable.CONFIG,
        store=StoreStrategy.NEVER,
    )


class KeptProgramSettings(LlmCallSettings):
    """The call settings of a node that keeps its endpoint's agent program open (Ask LLM, Stream LLM)."""

    program = setting[STRING](
        PROGRAM_STOPPED,
        label="Program",
        category="Answer",
        description=(
            "The endpoint's agent program, shared by every Ask LLM and Stream LLM that calls it: "
            "stopped, starting or running. While it runs, each call opens a fresh, empty session in it "
            "and skips the program's start; it stops once the last graph that called it stops. It stays "
            "stopped for a program that cannot close a session: each call then starts its own. Hidden "
            "for a server"
        ),
        widget=LabelWidget.config(),
        promotable=Promotable.OUTLET | Promotable.CONFIG,
        store=StoreStrategy.NEVER,
    )


class LlmProgress(ProgressSettings):
    """How much of the answer has arrived."""

    main = progress_field("Answer")


def request_of(
    settings: Any, prompt: str, schema: dict[str, Any] | None = None, image: Any = None
) -> TextRequest:
    """Return the request a node's settings, its prompt, its parsed *Schema* and its *Image* make.

    The image is sent only while *Image input* is on, shrunk to *Max image size*; an empty
    one sends none.
    """
    encoded = encode_image(image, settings.max_image_size) if settings.use_image else None
    return TextRequest(
        prompt=prompt,
        system=str(settings.system or ""),
        temperature=settings.temperature,
        max_tokens=settings.max_tokens,
        top_p=settings.top_p,
        seed=settings.seed,
        stop=stop_sequences(settings.stop),
        reasoning_effort=effort(settings.reasoning_effort),
        schema=schema,
        image=encoded,
    )


def add_image_inlet(node: Any) -> None:
    """Add the *Image* inlet while ``node``'s *Image input* is on."""
    if not node.settings.use_image:
        return
    from haybale_image.types.image import IMAGE

    node.add(
        IMAGE.as_inlet(
            IMAGE_PORT,
            label="Image",
            description="A picture the model looks at with the prompt; empty sends the prompt alone",
        )
    )


def rebuild_image_inlet(node: Any) -> None:
    """Add or remove the *Image* inlet after *Image input* changed; an edge to a kept inlet stays."""
    with node.rejig(include=rf"^{IMAGE_PORT}$"):
        add_image_inlet(node)
    show_image_size(node)


def show_image_size(node: Any) -> None:
    """Show *Max image size* only while *Image input* is on."""
    state = UiState.NORMAL if node.settings.use_image else UiState.HIDDEN
    node.settings._set_ui_state("max_image_size", state)


def stop_sequences(text: Any) -> tuple[str, ...] | None:
    """Return *Stop sequences*' lines, blank ones skipped; ``None`` when there are none."""
    lines = tuple(line for line in str(text or "").splitlines() if line.strip())
    return lines or None


def effort(choice: Any) -> str | None:
    """Return *Reasoning effort* as sent, or ``None`` for the default (nothing sent)."""
    value = str(choice or "").strip()
    return None if value in ("", DEFAULT_EFFORT) else value


def usage_text(usage: dict[str, int]) -> str:
    """Return token counts as *Usage* shows them: ``prompt=12 completion=80 total=92``."""
    return " ".join(f"{key}={usage[key]}" for key in USAGE_ORDER if key in usage)


def give_answer(node: Any, usage: dict[str, int], thinking: str) -> None:
    """Write an answer's token counts and reasoning into ``node``'s *Usage* and *Thinking*."""
    settings = node.settings
    text = usage_text(usage)
    if settings.usage != text:
        settings.usage = text
    if settings.thinking != thinking:
        settings.thinking = thinking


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
    (:func:`show_features`); the call still runs.

    Raises:
        Cancelled: The graph is stopping.
        LlmError: The endpoint is missing or the call failed; the node shows why. A refusal
            of a request that carried a setting of unknown support names that setting.
    """
    backend = backend if backend is not None else open_backend(name)
    checked = check_request(backend.endpoint, request)
    show_features(node, backend.endpoint)
    give_answer(node, {}, "")  # a failed call leaves no counts of an earlier one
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
    show(node, result_notes(result))
    give_answer(node, result.usage, result.thinking)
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


def check_settings(node: Any) -> None:
    """Check ``node``'s settings against the endpoint it picks, before any run.

    Shows the same warnings a run would (:func:`show_features`). An endpoint not picked,
    not on this machine, or in a broken file checks nothing: the run says why.
    """
    name = str(node.settings.endpoint or "").strip()
    found: LlmEndpoint | None = None
    if name:
        try:
            found = next((e for e in load_endpoints() if e.name == name), None)
        except ProfileError:
            found = None
    show_features(node, found)


def show_features(node: Any, endpoint: LlmEndpoint | None) -> None:
    """Mark each setting ``endpoint`` does not support, on the node's panel and card.

    Left empty, the setting is greyed out, since it would not be sent; set, it stays
    editable so it can be cleared, and the card warns that it is not sent. A setting asked
    for in the prompt instead (the *Schema*) is never greyed out. ``None`` (no endpoint
    known) marks nothing. A setting the node lacks (Stream LLM has no *Schema*) is skipped.
    """
    settings = node.settings
    warnings: list[str] = []
    for item in FEATURES:
        if item.field is None or not hasattr(settings, item.field):
            continue
        state = UiState.NORMAL
        if endpoint is not None and endpoint.supports(item.key) is False:
            value = getattr(settings, item.field)
            if value is None or value is False or value in ("", DEFAULT_EFFORT):
                state = UiState.NORMAL if item.in_prompt else UiState.DISABLED
            else:
                warnings.append(left_out_text(endpoint, item))
        settings._set_ui_state(item.field, state)
    node.wrapper.replace_warnings(
        FEATURES_KIND, [NodeWarning(m, source_version=None, kind=FEATURES_KIND) for m in warnings]
    )


def show_program(node: Any) -> None:
    """Show *Program* unless the node's endpoint is known to be a server."""
    name = str(node.settings.endpoint or "").strip()
    server = False
    if name:
        try:
            found = next((e for e in load_endpoints() if e.name == name), None)
        except ProfileError:
            found = None
        server = found is not None and not found.is_agent
    node.settings._set_ui_state("program", UiState.HIDDEN if server else UiState.NORMAL)


def kept_open(node: Any, backend: TextBackend) -> TextBackend:
    """Return what answers ``node``'s call: its endpoint's kept-open agent program, or the server.

    The node holds the program until :func:`release_program`, and its *Program* shows the
    program's state.
    """
    if not isinstance(backend, AgentBackend):
        release_program(node, forget=True)
        return backend
    return PROGRAMS.answerer(id(node), backend, lambda state: _show_state(node, state))


def release_program(node: Any, *, forget: bool = False) -> None:
    """``node`` lets go of its agent program (its graph stops); the last node to let go stops it.

    ``forget``: the node is removed, or calls a server now; its *Program* says ``stopped``.
    """
    PROGRAMS.release(id(node), forget=forget)
    if forget:
        _show_state(node, PROGRAM_STOPPED)


def _show_state(node: Any, state: str) -> None:
    if node.settings.program != state:
        node.settings.program = state
