"""LLM Conversation — a conversation with an LLM endpoint: each Ask is a turn that remembers the earlier ones."""

from __future__ import annotations

import dataclasses
from typing import Any

from haybale_core.types import LIST, POOLED
from haywire.api import (
    EXEC,
    INT,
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
from haybale_agents.llm.agent_backend import PROGRAM_STOPPED, AgentBackend, AgentSession
from haybale_agents.llm.backend import Cancelled, LlmError, TextBackend, Turn, open_backend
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

NEW = "new"
ASKING = "asking"
READY = "ready"
FAILED = "failed"
STATES = (NEW, ASKING, READY, FAILED)
"""What *State* says: no turns yet, a turn under way, turns held and waiting, the last Ask failed."""

ENDING_SETTINGS = frozenset({"endpoint", "system"})
"""The settings whose change ends the conversation: its turns were made under others."""

WRITTEN_SETTINGS = frozenset({"usage", "thinking", "state", "program", "turns"})
"""The settings the node writes itself."""


class LlmConversationSettings(LlmCallSettings):
    """LLM Conversation's call settings, and what the conversation is doing now."""

    state = setting[STRING](
        NEW,
        label="State",
        category="Conversation",
        description=(
            "new: no turns yet; asking: a turn is under way; ready: it holds Turns turns and waits for "
            "the next Ask; failed: the last Ask failed, the turn was not kept and the conversation is "
            "unchanged. Promote it to config to show it on the card, or to an outlet to read it in the graph"
        ),
        widget=LabelWidget.config(),
        promotable=Promotable.OUTLET | Promotable.CONFIG,
        store=StoreStrategy.NEVER,
    )
    program = setting[STRING](
        PROGRAM_STOPPED,
        label="Program",
        category="Conversation",
        description=(
            "An agent program's state: stopped, starting or running. While stopped, the next Ask starts "
            "it and sends it the earlier turns first, which takes longer and costs their tokens again. "
            "Hidden for a server"
        ),
        widget=LabelWidget.config(),
        promotable=Promotable.OUTLET | Promotable.CONFIG,
        store=StoreStrategy.NEVER,
    )
    turns = setting[INT](
        0,
        label="Turns",
        category="Conversation",
        description=(
            "The turns the conversation holds, each a prompt and its answer, all sent again with each "
            "Ask; Reset, a new Endpoint or System set it to 0. Promote it to an outlet to Reset from "
            "the graph at a count, or to config to show it on the card"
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
    as on Ask LLM.

    What the conversation is doing shows under *Conversation* in the panel; promote any
    of these to the card, or to an outlet so the graph can act on it:

    - `State`: `new` (no turns yet), `asking` (a turn is under way), `ready` (it holds
      `Turns` turns and waits) or `failed` (the last `Ask` failed: the turn was not kept,
      the conversation is unchanged and the error is on the node).
    - `Turns`: how many turns it holds. Every turn is sent again with each `Ask`, so a
      long conversation costs more tokens at every turn: to keep it short, `Reset` from
      the graph at a count of your choice.
    - `Program` (an agent program only): `stopped`, `starting` or `running`.

    The conversation changes only through what you or the graph do:

    - `Reset` ends it: the next `Ask` starts a new one. So does a change of `Endpoint` or
      `System`, or of the endpoint's server, model or program in the Agents editor: the
      earlier turns were made under other instructions or another model.
    - A picture is sent only with its own turn: an earlier turn carries `[image]` in its
      place, so a camera loop does not resend every frame it saw. A running agent program
      keeps in mind what it has seen.
    - It lives while the studio runs: it is not saved with the graph, so opening the graph
      again starts a new one, and opening it makes no call. To keep one, save `History`
      yourself. Stopping the graph keeps it, and ends a call under way once the graph's
      stop grace (2 s) is over.

    An agent program (Claude Code, Codex), sandboxed as on Ask LLM, starts at the first
    `Ask` and keeps running between turns, so only that one waits for its start-up. It
    stops when the graph stops, on `Reset`, on a change that ends the conversation, when
    an `Ask` fails, and when the node is removed. While it is stopped, the next `Ask`
    starts it again and sends it the earlier turns first, as one transcript. A server
    keeps nothing between calls: it gets every turn with each one.

    No endpoint picked, or no prompt, is a warning on the card and nothing is asked.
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
        self._show_program()

    def _on_settings_changed(self, name: str, value: Any, old: Any) -> None:
        if name in WRITTEN_SETTINGS:
            return
        if name == "use_image":
            rebuild_image_inlet(self)
        if name in CHECKED_SETTINGS:
            check_settings(self)
        if name == "endpoint":
            self._show_program()
        if name in ENDING_SETTINGS:
            self.end_conversation()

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
        self._set("state", NEW)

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
        try:
            backend = open_backend(name)
        except LlmError:
            self._set("state", FAILED)
            raise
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
        self._set("state", ASKING)
        try:
            result = call(self, context, name, request, on_text=take, backend=self._answerer(backend))
        except Cancelled:
            self._set("state", READY if self.cache.turns else NEW)
            return None
        except LlmError:
            self._set("state", FAILED)
            raise
        for stream in streams:
            stream.send(context, stream.splitter.flush(), last=True)
        self.cache.turns.append(Turn(request.prompt, result.text, image=sent_image))
        self._give_history()
        self._set("state", READY)
        self.out("text", result.text)
        return "done"

    def _answerer(self, backend: TextBackend) -> TextBackend:
        """Return what answers this turn: the conversation's open agent program, or the server."""
        if not isinstance(backend, AgentBackend):
            self._close_session()
            return backend
        session: AgentSession | None = self.cache.session
        if session is None:
            session = self.cache.session = AgentSession(backend, lambda state: self._set("program", state))
        return session

    def _close_session(self) -> None:
        session: AgentSession | None = getattr(self.cache, "session", None)
        self.cache.session = None
        if session is not None:
            session.close()

    def _give_history(self) -> None:
        turns: list[Turn] = self.cache.turns
        history: list[dict[str, str]] = []
        for turn in turns:
            history.append({"role": "user", "text": turn.asked})
            history.append({"role": "assistant", "text": turn.answer})
        self.out("history", history)
        self._set("turns", len(turns))

    def _set(self, name: str, value: Any) -> None:
        if getattr(self.settings, name) != value:
            setattr(self.settings, name, value)

    def _show_program(self) -> None:
        """Show *Program* unless the endpoint is known to be a server."""
        name = str(self.settings.endpoint or "").strip()
        server = False
        if name:
            try:
                found = next((e for e in load_endpoints() if e.name == name), None)
            except ProfileError:
                found = None
            server = found is not None and not found.is_agent
        self.settings._set_ui_state("program", UiState.HIDDEN if server else UiState.NORMAL)
