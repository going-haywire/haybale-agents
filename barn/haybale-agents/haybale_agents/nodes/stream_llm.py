"""Stream LLM — a prompt in, the answer out in chunks to LLM Chunk Events while it arrives."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from haywire.api import EXEC, STRING, BaseNode, ExecutionContext, NodeType, TextWidget, bag, node

from haybale_agents.llm.backend import Cancelled
from haybale_agents.llm.node_support import (
    CHECKED_SETTINGS,
    KeptProgramSettings,
    LlmProgress,
    add_image_inlet,
    call,
    check_settings,
    rebuild_image_inlet,
    show_image_size,
    endpoint_name,
    request_of,
    kept_open,
    release_program,
    show_program,
    warn,
)
from haybale_agents.llm.backend import open_backend
from haybale_agents.llm.split import SENTENCE, UNITS, Splitter


@node(
    label="Stream LLM",
    description="Sends a prompt to an LLM endpoint and gives out the answer in chunks while it arrives",
    menu="agents",
    search_tags=["llm", "ai", "prompt", "stream", "chunk", "sentence", "model", "openai", "ollama"],
    node_type=NodeType.CONTROL,
)
class StreamLlmNode(BaseNode):
    """Sends a prompt to an LLM endpoint (a server or an agent program) when `Ask` fires, and sends the answer in chunks
    to LLM Chunk Events while it arrives.

    Connect the `Listen` of one or more LLM Chunk Events to `Chunks`. Each event says what
    a chunk is for it (its `Split`: sentence, line, word or piece), and gets the answer cut
    that way, chunk by chunk, in order; `Last` marks the final one. So one stream can feed a
    voice by sentences and a display by words at once.

    `Done` fires once the answer is complete, with the whole answer on `Text`. The
    `Endpoint`, `Prompt`, `System`, `Temperature`, `Top P`, `Max tokens`, `Seed`,
    `Stop sequences`, `Reasoning effort` and `Image input` (with its `Image` inlet and
    `Max image size`) are as on Ask LLM, which also says how a
    setting the endpoint does not support is shown. `Usage` and `Thinking` are written
    once the answer is complete, as on Ask LLM; the reasoning never goes to the chunks. An
    agent program is kept running between calls as on Ask LLM, shared with it, and
    `Program` shows its state. No
    endpoint picked, or no prompt, is a warning on the card and nothing is asked; a
    missing endpoint or a failed call is an error on the node, with the reason, and
    stopping the graph ends the call once the graph's stop grace (2 s) is over. Each `Ask`
    makes a new call.

    A stream is never pooled (ADR 0097): every listener gets every chunk.
    """

    settings = bag(KeptProgramSettings)
    progress = bag(LlmProgress)

    def init(self) -> None:
        from haybale_core.types import POOLED

        from haybale_agents.types.llm_chunk_callback import LLM_CHUNK_CALLBACK

        self.add(EXEC.as_inlet("ask", label="Ask"))
        self.add(
            STRING.as_inlet(
                "prompt", label="Prompt", widget=TextWidget.config(), description="What to ask the model"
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
        self.add(STRING.as_outlet("text", label="Text", description="The whole answer, once Done fires"))
        add_image_inlet(self)

    def post_init(self) -> None:
        self.settings._subscribe(self._on_settings_changed)
        check_settings(self)
        show_image_size(self)
        show_program(self)

    def on_shutdown(self, context: ExecutionContext) -> None:
        """The graph stops: the node lets go of its agent program."""
        release_program(self)

    def on_teardown(self) -> None:
        release_program(self, forget=True)

    def _on_settings_changed(self, name: str, value: Any, old: Any) -> None:
        """Check the settings against the endpoint as soon as one of them changes."""
        if name == "use_image":
            rebuild_image_inlet(self)
        if name in CHECKED_SETTINGS:
            check_settings(self)
        if name == "endpoint":
            show_program(self)

    def worker(
        self, context: ExecutionContext, prompt: str = "", chunks: Any = None, image: Any = None
    ) -> str | None:
        name = endpoint_name(self)
        if name is None:
            return None
        if not (prompt or "").strip():
            warn(self, "No prompt: connect or type one")
            return None
        streams = _streams(chunks)

        def take(piece: str) -> None:
            for stream in streams:
                for chunk in stream.splitter.feed(piece):
                    stream.send(context, chunk, last=False)

        try:
            request = request_of(self.settings, prompt or "", image=image)
            backend = kept_open(self, open_backend(name))
            result = call(self, context, name, request, on_text=take, backend=backend)
        except Cancelled:
            return None
        for stream in streams:
            stream.send(context, stream.splitter.flush(), last=True)
        self.out("text", result.text)
        return "done"


@dataclass
class _Stream:
    """The listeners that split one way, with their splitter: one emit per chunk names them all."""

    splitter: Splitter
    names: list[str] = field(default_factory=list)
    sent: str = ""
    index: int = 0

    def send(self, context: ExecutionContext, chunk: str, *, last: bool) -> None:
        self.sent += chunk
        payload = {"chunk": chunk, "text": self.sent, "index": self.index, "last": last}
        context.emit_callback(event_name=self.names, payload=payload)
        self.index += 1


def _streams(chunks: Any) -> list[_Stream]:
    """Group the subscribed listeners by their Split, in the order they appear."""
    streams: dict[str, _Stream] = {}
    for subscription in (chunks or {}).values():
        listener = getattr(subscription, "name", None)
        if not listener:
            continue
        unit = getattr(subscription, "split", SENTENCE)
        unit = unit if unit in UNITS else SENTENCE
        streams.setdefault(unit, _Stream(Splitter(unit))).names.append(listener)
    return list(streams.values())
