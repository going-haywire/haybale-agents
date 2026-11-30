"""LLM Chunk Event — runs its flow for each chunk of a streamed LLM answer."""

from __future__ import annotations

from haywire.api import (
    BOOL,
    EXEC,
    INT,
    STRING,
    BaseNode,
    CallbackEvent,
    ExecutionContext,
    NodeType,
    QueueMode,
    node,
)

MAX_QUEUE = 1024
"""Chunks held while the flow runs behind: a stream's chunks are never dropped below it."""


@node(
    label="LLM Chunk Event",
    description="Triggered for each chunk of an answer Stream LLM sends",
    menu="agents",
    search_tags=["llm", "stream", "chunk", "sentence", "event", "callback", "text"],
    node_type=NodeType.EVENT,
)
class LlmChunkEventNode(BaseNode):
    """Runs its flow once per chunk of the answer Stream LLM sends.

    Connect `Listen` to Stream LLM's `Chunks`. The chunks arrive in order, and every one
    of them: a stream is never pooled (ADR 0097), since a flow that got only some chunks
    would read broken text. While the flow runs behind, the chunks wait.

    Outputs:
        chunk_ready: Control flow when a chunk arrives
        chunk: The new text, with its trailing white space; the last chunk may be empty
        text: The answer so far, this chunk included
        index: The chunk's number, from 0
        last: True on the final chunk of the answer
    """

    def init(self) -> None:
        from haybale_agents.types.llm_chunk_callback import LLM_CHUNK_CALLBACK

        self.add(LLM_CHUNK_CALLBACK.as_outlet("listen_callback", label="Listen"))
        self.add(EXEC.as_outlet("chunk_ready", label="Chunk Ready"))
        self.add(STRING.as_outlet("chunk", label="Chunk"))
        self.add(STRING.as_outlet("text", label="Text so far"))
        self.add(INT.as_outlet("index", label="Index"))
        self.add(BOOL.as_outlet("last", label="Last"))

    def post_init(self) -> None:
        from haybale_agents.types.llm_chunk_callback import LLM_CHUNK_CALLBACK

        # A copy or a loaded graph restores the saved id; the listener publishes the id it listens on.
        self.out("listen_callback", LLM_CHUNK_CALLBACK(name=self.node_id))
        self.event_subscription = CallbackEvent(
            event_name=self.node_id, queue_mode=QueueMode.BLOCK, max_queue_size=MAX_QUEUE
        )

    def worker(self, context: ExecutionContext) -> str | None:
        payload = context.trigger.payload if context.trigger else None
        if not isinstance(payload, dict) or not isinstance(payload.get("chunk"), str):
            return None
        self.out("chunk", payload["chunk"])
        self.out("text", payload.get("text", ""))
        self.out("index", payload.get("index", 0))
        self.out("last", bool(payload.get("last", False)))
        return "chunk_ready"
