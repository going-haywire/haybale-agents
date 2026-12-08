"""LLM Chunk Event — runs its flow for each chunk of a streamed LLM answer, cut as it says."""

from __future__ import annotations

from typing import Any

from haywire.api import (
    BOOL,
    CHOICES,
    EXEC,
    INT,
    STRING,
    BaseNode,
    CallbackEvent,
    ExecutionContext,
    NodeSettings,
    NodeType,
    Promotable,
    QueueMode,
    bag,
    node,
    setting,
)

from haybale_agents.llm.split import SENTENCE, UNITS

MAX_QUEUE = 1024
"""Chunks held while the flow runs behind: a stream's chunks are never dropped below it."""


class ChunkSettings(NodeSettings):
    """What one chunk is for this listener."""

    split = setting[CHOICES](
        SENTENCE,
        label="Split",
        description=(
            "What one chunk is: a sentence, a line, a word, or a piece as the server sends it "
            "(a few characters). Applies from the next answer"
        ),
        widget_config={"options": list(UNITS)},
        promotable=Promotable.CONFIG,
    )


@node(
    label="LLM Chunk Event",
    description="Triggered for each chunk of an answer Stream LLM or LLM Conversation sends, cut by its Split",
    menu="agents",
    search_tags=["llm", "stream", "chunk", "sentence", "word", "event", "callback", "text"],
    node_type=NodeType.EVENT,
)
class LlmChunkEventNode(BaseNode):
    """Runs its flow once per chunk of the answer Stream LLM (or LLM Conversation) sends, cut
    the way `Split` says.

    Connect `Listen` to the `Chunks` of Stream LLM or LLM Conversation. `Split` decides what
    a chunk is for this listener: a `sentence` (the default, what a voice needs), a `line`, a
    `word`, or a `piece` as the server sends it, a few characters. A chunk comes only once it is
    complete, so the flow waits for the end of a sentence; a list's number ("1. ") stays
    with its sentence. Several Chunk Events on one Stream LLM can each split their own way:
    one speaks sentences while another shows the words as they come.

    Every chunk ends with its white space, so the chunks joined are the answer. The chunks
    arrive in order, and every one of them: a stream is never pooled (ADR 0097). While the
    flow runs behind, the chunks wait. A new `Split` applies from the next answer.

    Outputs:
        chunk_ready: Control flow when a chunk arrives
        chunk: The new text, with its trailing white space; the last chunk holds what is left and may be empty
        text: The answer so far, this chunk included
        index: The chunk's number in this answer, from 0
        last: True on the final chunk of the answer
    """

    chunking = bag(ChunkSettings)

    def init(self) -> None:
        from haybale_agents.types.llm_chunk_callback import LLM_CHUNK_CALLBACK

        self.add(LLM_CHUNK_CALLBACK.as_outlet("listen_callback", label="Listen"))
        self.add(EXEC.as_outlet("chunk_ready", label="Chunk Ready"))
        self.add(STRING.as_outlet("chunk", label="Chunk"))
        self.add(STRING.as_outlet("text", label="Text so far"))
        self.add(INT.as_outlet("index", label="Index"))
        self.add(BOOL.as_outlet("last", label="Last"))

    def post_init(self) -> None:
        self._publish()
        self.chunking._subscribe_field("split", self._on_split)
        self.event_subscription = CallbackEvent(
            event_name=self.node_id, queue_mode=QueueMode.BLOCK, max_queue_size=MAX_QUEUE
        )

    def _on_split(self, _value: Any, _old: Any) -> None:
        self._publish()

    def _publish(self) -> None:
        """Put this listener's id and Split on `Listen`; Stream LLM reads them at each `Ask`."""
        from haybale_agents.types.llm_chunk_callback import LLM_CHUNK_CALLBACK

        # A copy or a loaded graph restores the saved id; the listener publishes the id it listens on.
        split = str(self.chunking.split or SENTENCE)
        self.out("listen_callback", LLM_CHUNK_CALLBACK(name=self.node_id, split=split))

    def worker(self, context: ExecutionContext) -> str | None:
        payload = context.trigger.payload if context.trigger else None
        if not isinstance(payload, dict) or not isinstance(payload.get("chunk"), str):
            return None
        self.out("chunk", payload["chunk"])
        self.out("text", payload.get("text", ""))
        self.out("index", payload.get("index", 0))
        self.out("last", bool(payload.get("last", False)))
        return "chunk_ready"
