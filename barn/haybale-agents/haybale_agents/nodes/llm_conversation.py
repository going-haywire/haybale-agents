"""LLM Conversation — a conversation with an LLM endpoint: each Ask is a turn that remembers the earlier ones."""

from __future__ import annotations

import dataclasses
from typing import Any

from haybale_core.types import LIST, POOLED
from haywire.api import (
    EXEC,
    INT,
    OPTIONAL,
    STRING,
    BaseNode,
    ExecutionContext,
    LabelWidget,
    NodeType,
    Promotable,
    StoreStrategy,
    TextWidget,
    UiState,
    bag,
    node,
    setting,
)

from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm.agent_backend import AgentBackend, AgentSession
from haybale_agents.llm.backend import Cancelled, TextBackend, Turn, open_backend
from haybale_agents.llm.capabilities import check_request
from haybale_agents.llm.endpoints import load_endpoints
from haybale_agents.llm.node_support import (
    CHECKED_SETTINGS,
    LlmCallSettings,
    LlmProgress,
    add_image_inlet,
    call,
    check_settings,
    endpoint_name,
    rebuild_image_inlet,
    request_of,
    show_image_size,
    warn,
)
from haybale_agents.nodes.stream_llm import _streams
from haybale_agents.types.llm_chunk_callback import LLM_CHUNK_CALLBACK

DEFAULT_TURNS_KEPT = 20
DEFAULT_KEEP_OPEN_S = 300

ENDING_SETTINGS = frozenset({"endpoint", "system"})
"""The settings whose change ends the conversation: its turns were made under others."""

WRITTEN_SETTINGS = frozenset({"usage", "thinking", "turns"})
"""The settings the node writes itself."""


class LlmConversationSettings(LlmCallSettings):
    """LLM Conversation's call settings, and how much of the conversation it keeps."""

    turns_kept = setting[OPTIONAL[INT]](
        DEFAULT_TURNS_KEPT,
        min=0,
        max=10_000,
        label="Turns kept",
        description=(
            "How many earlier turns (a prompt and its answer) go with each call; none keeps them all. "
            "More turns cost more tokens at every call"
        ),
    )
    keep_open = setting[OPTIONAL[INT]](
        DEFAULT_KEEP_OPEN_S,
        min=0,
        max=86_400,
        label="Keep open (s)",
        description=(
            "How long an agent program stays open with no turn, in seconds; none keeps it open until the "
            "graph stops, 0 stops it after each turn. Shown only for an agent program"
        ),
    )
    turns = setting[INT](
        0,
        label="Turns",
        category="Answer",
        description=(
            "The turns the conversation keeps now; Reset, a new Endpoint or System set it to 0. Promote it "
            "to config to show it on the card, or to an outlet to read it in the graph"
        ),
        widget=LabelWidget.config(),
        promotable=Promotable.OUTLET | Promotable.CONFIG,
        store=StoreStrategy.NEVER,
    )


@node(
    label="LLM Conversation",
    description="A conversation with an LLM endpoint: each Ask is a turn that remembers the earlier ones",
    menu="agents",
    search_tags=[
        "llm",
        "ai",
        "prompt",
        "model",
        "chat",
        "conversation",
        "history",
        "memory",
        "turn",
        "dialog",
        "agent",
        "claude",
        "codex",
        "openai",
        "ollama",
    ],
    node_type=NodeType.CONTROL,
)
class LlmConversationNode(BaseNode):
    """A conversation with an LLM endpoint (a server or an agent program): each `Ask` sends
    `Prompt` as the next turn, and the model answers knowing the earlier turns.

    Ask LLM and Stream LLM forget each call; this node remembers. Each `Ask` is a new,
    paid call, even with the same prompt as before. `Done` fires once the answer is
    complete, with this turn's answer on `Text` and the turns so far on `History`: a list,
    oldest first, of `{"role": "user", "text": …}` and `{"role": "assistant", "text": …}`.
    Connect the `Listen` of LLM Chunk Events to `Chunks` to get the answer in chunks
    while it arrives, as on Stream LLM.

    The `Endpoint`, `Prompt`, `System`, `Temperature`, `Top P`, `Max tokens`, `Seed`,
    `Stop sequences`, `Reasoning effort` and `Image input` (with its `Image` inlet and
    `Max image size`) are as on Ask LLM, which also says how a setting the endpoint does
    not support is shown. `Usage` and `Thinking` are written once the answer is complete,
    as on Ask LLM, and `Turns` says how many turns the conversation keeps.

    - `Turns kept` (20 by default): how many earlier turns go with each call; empty keeps
      them all. Every turn kept is sent again at each call, so a long conversation costs
      more tokens at every turn.
    - `Reset` ends the conversation: the next `Ask` starts a new one. So does a change
      of `Endpoint` or `System`, or of the endpoint's server, model or program in the
      Agents editor: the earlier turns were made under other instructions or another model.
    - A picture is sent only with its own turn: an earlier turn carries `[image]` in its
      place, so a camera loop does not resend every frame it saw. An agent program that
      stays open keeps in mind what it has seen.

    The conversation lives while the studio runs: it is not saved with the graph, so
    opening the graph again starts a new one, and opening it makes no call. To keep a
    conversation, save `History` yourself. Stopping the graph keeps the conversation and
    ends a call under way once the graph's stop grace (2 s) is over.

    An agent program (Claude Code, Codex) stays open between turns, sandboxed as on Ask
    LLM, so only the first turn waits for its start-up. It stops after `Keep open (s)`
    (300 by default) without a turn, when the graph stops, on `Reset`, and when the node
    is removed; the next turn starts it again and sends it the earlier turns first. Once
    it holds twice the `Turns kept`, it starts again with the turns kept, so its memory
    follows the same limit. A server keeps nothing between calls: it gets the turns kept
    with each one.

    No endpoint picked, or no prompt, is a warning on the card and nothing is asked; a
    missing endpoint or a failed call is an error on the node, with the reason, and the
    failed turn is not kept.
    """

    settings = bag(LlmConversationSettings)
    progress = bag(LlmProgress)

    def init(self) -> None:
        self.add(EXEC.as_inlet("ask", label="Ask", description="Send Prompt as the next turn"))
        self.add(
            EXEC.as_inlet(
                "reset", label="Reset", description="End the conversation: the next Ask starts anew"
            )
        )
        self.add(
            STRING.as_inlet(
                "prompt", label="Prompt", widget=TextWidget.config(), description="What to say this turn"
            )
        )
        self.add(
            POOLED[LLM_CHUNK_CALLBACK].as_inlet(
                "chunks",
                label="Chunks",
                description="The Listen of each LLM Chunk Event: each gets the answer cut by its own Split",
            )
        )
        self.add(EXEC.as_outlet("done", label="Done"))
        self.add(
            STRING.as_outlet(
                "text",
                label="Text",
                description="This turn's whole answer, once Done fires",
                store_strategy=StoreStrategy.NEVER,  # the conversation is not saved with the graph
            )
        )
        self.add(
            LIST.as_outlet(
                "history",
                label="History",
                description='The turns kept, oldest first: {"role": "user" or "assistant", "text": …} each',
                store_strategy=StoreStrategy.NEVER,
            )
        )
        add_image_inlet(self)

    def post_init(self) -> None:
        self.cache.turns = []
        self.cache.session = None
        self.cache.key = None
        self.settings._subscribe(self._on_settings_changed)
        check_settings(self)
        show_image_size(self)
        self._show_keep_open()

    def _on_settings_changed(self, name: str, value: Any, old: Any) -> None:
        if name in WRITTEN_SETTINGS:
            return
        if name == "use_image":
            rebuild_image_inlet(self)
        if name in CHECKED_SETTINGS:
            check_settings(self)
        if name == "endpoint":
            self._show_keep_open()
        if name in ENDING_SETTINGS:
            self.end_conversation()
        elif name == "turns_kept":
            self._trim()
            self._give_history()

    def on_shutdown(self, context: ExecutionContext) -> None:
        """The graph stops: the agent program stops too; the conversation stays."""
        self._close_session()

    def on_teardown(self) -> None:
        self._close_session()

    def end_conversation(self) -> None:
        """Forget every turn and stop the agent program: the next Ask starts a new conversation."""
        self._close_session()
        self.cache.turns = []
        self.cache.key = None
        self._give_history()

    def worker(
        self, context: ExecutionContext, prompt: str = "", chunks: Any = None, image: Any = None
    ) -> str | None:
        if context.control_pin == "reset":
            self.end_conversation()
            return None
        name = endpoint_name(self)
        if name is None:
            return None
        if not (prompt or "").strip():
            warn(self, "No prompt: connect or type one")
            return None
        request = request_of(self.settings, prompt or "", image=image)
        backend = open_backend(name)
        key = (name, backend.identity, request.system)
        if self.cache.key != key:
            self.end_conversation()  # another model, program or instructions: a new conversation
            self.cache.key = key
        request = dataclasses.replace(request, history=tuple(self.cache.turns))
        streams = _streams(chunks)

        def take(piece: str) -> None:
            for stream in streams:
                for chunk in stream.splitter.feed(piece):
                    stream.send(context, chunk, last=False)

        sent_image = check_request(backend.endpoint, request).request.image is not None
        try:
            result = call(self, context, name, request, on_text=take, backend=self._answerer(backend))
        except Cancelled:
            return None
        for stream in streams:
            stream.send(context, stream.splitter.flush(), last=True)
        self.cache.turns.append(Turn(request.prompt, result.text, image=sent_image))
        self._trim()
        self._give_history()
        self.out("text", result.text)
        return "done"

    def _answerer(self, backend: TextBackend) -> TextBackend:
        """Return what answers this turn: the conversation's open agent program, or the server."""
        if not isinstance(backend, AgentBackend):
            self._close_session()
            return backend
        keep_open = self.settings.keep_open
        session: AgentSession | None = self.cache.session
        if session is None:
            session = self.cache.session = AgentSession(backend, _seconds(keep_open))
        session.keep_open = _seconds(keep_open)  # a program started from now on waits this long
        return session

    def _close_session(self) -> None:
        session: AgentSession | None = getattr(self.cache, "session", None)
        self.cache.session = None
        if session is not None:
            session.close()

    def _trim(self) -> None:
        kept = self.settings.turns_kept
        turns: list[Turn] = self.cache.turns
        if kept is not None and len(turns) > kept:
            del turns[: len(turns) - kept]

    def _give_history(self) -> None:
        turns: list[Turn] = self.cache.turns
        history: list[dict[str, str]] = []
        for turn in turns:
            history.append({"role": "user", "text": turn.asked})
            history.append({"role": "assistant", "text": turn.answer})
        self.out("history", history)
        if self.settings.turns != len(turns):
            self.settings.turns = len(turns)

    def _show_keep_open(self) -> None:
        """Show *Keep open (s)* unless the endpoint is known to be a server."""
        name = str(self.settings.endpoint or "").strip()
        server = False
        if name:
            try:
                found = next((e for e in load_endpoints() if e.name == name), None)
            except ProfileError:
                found = None
            server = found is not None and not found.is_agent
        self.settings._set_ui_state("keep_open", UiState.HIDDEN if server else UiState.NORMAL)


def _seconds(value: int | None) -> float | None:
    return None if value is None else float(value)
