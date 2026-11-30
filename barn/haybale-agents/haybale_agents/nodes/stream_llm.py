"""Stream LLM — a prompt in, the answer out in chunks to LLM Chunk Events while it arrives."""

from __future__ import annotations

from typing import Any

from haywire.api import (
    CHOICES,
    EXEC,
    STRING,
    BaseNode,
    ExecutionContext,
    NodeSettings,
    NodeType,
    Promotable,
    TextWidget,
    bag,
    node,
    setting,
)

from haybale_agents.llm.backend import Cancelled
from haybale_agents.llm.node_support import (
    LlmCallSettings,
    LlmProgress,
    call,
    endpoint_name,
    request_of,
)
from haybale_agents.llm.split import SENTENCE, UNITS, Splitter


class StreamSettings(NodeSettings):
    """What one chunk is."""

    split = setting[CHOICES](
        SENTENCE,
        label="Split",
        description=(
            "What one chunk is: a sentence, a line, a word, or a piece as the server sends it "
            "(a few characters)"
        ),
        widget_config={"options": list(UNITS)},
        promotable=Promotable.CONFIG,
    )


@node(
    label="Stream LLM",
    description="Sends a prompt to an LLM endpoint and gives out the answer in chunks while it arrives",
    menu="agents",
    search_tags=["llm", "ai", "prompt", "stream", "chunk", "sentence", "model", "openai", "ollama"],
    node_type=NodeType.CONTROL,
)
class StreamLlmNode(BaseNode):
    """Sends a prompt to an LLM endpoint when `Ask` fires, and sends the answer in chunks
    to LLM Chunk Events while it arrives.

    Connect the `Listen` of one or more LLM Chunk Events to `Chunks`: each one's flow runs
    once per chunk, in order, with the chunk, the text so far and `Last` on the final one. `Split` decides
    what a chunk is: a `sentence` (the default, what a voice needs), a `line`, a `word`,
    or a `piece` as the server sends it, a few characters. Every chunk ends with its
    white space, so the chunks joined are the answer; the last chunk holds what is left
    and may be empty.

    `Done` fires once the answer is complete, with the whole answer on `Text`. The
    `Endpoint`, `Prompt`, `System`, `Temperature` and `Max tokens` are as on Ask LLM; a
    missing endpoint or a failed call is an error on the node, with the reason, and
    stopping the graph ends the call once the graph's stop grace (2 s) is over. Each `Ask` makes a new call.

    A stream is never pooled (ADR 0097): every listener gets every chunk, so one can speak
    the sentences while another shows them.
    """

    settings = bag(LlmCallSettings)
    stream = bag(StreamSettings)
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
        with self.fold("Advanced", default=False):
            self.add(
                STRING.as_inlet(
                    "system",
                    label="System",
                    widget=TextWidget.config(),
                    description="Instructions the model reads before the prompt",
                )
            )
        self.add(
            POOLED[LLM_CHUNK_CALLBACK].as_inlet(
                "chunks",
                label="Chunks",
                description="The Listen of each LLM Chunk Event: every one gets each chunk",
            )
        )
        self.add(EXEC.as_outlet("done", label="Done"))
        self.add(STRING.as_outlet("text", label="Text", description="The whole answer, once Done fires"))

    def worker(
        self, context: ExecutionContext, prompt: str = "", system: str = "", chunks: Any = None
    ) -> str | None:
        name = endpoint_name(self.settings)
        if not (prompt or "").strip():
            raise ValueError("no prompt: connect or type one")
        listeners = [n for sub in (chunks or {}).values() if (n := getattr(sub, "name", None))]
        splitter = Splitter(str(self.stream.split or SENTENCE))
        sent = ""
        index = 0

        def send(chunk: str, last: bool) -> None:
            nonlocal sent, index
            sent += chunk
            if listeners:
                # One emit for every listener: each gets each chunk (a stream is never pooled).
                payload = {"chunk": chunk, "text": sent, "index": index, "last": last}
                context.emit_callback(event_name=listeners, payload=payload)
            index += 1

        def take(piece: str) -> None:
            for chunk in splitter.feed(piece):
                send(chunk, last=False)

        try:
            result = call(self, context, name, request_of(self.settings, prompt or "", system), on_text=take)
        except Cancelled:
            return None
        send(splitter.flush(), last=True)
        self.out("text", result.text)
        return "done"
