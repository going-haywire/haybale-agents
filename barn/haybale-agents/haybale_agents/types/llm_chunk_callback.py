"""LLM_CHUNK_CALLBACK — the subscription between Stream LLM (or LLM Conversation) and an LLM Chunk Event node."""

from __future__ import annotations

from dataclasses import dataclass

from haywire.api import BaseType, CallbackWire, type


@type(
    label="LLM Chunk Callback",
    description="Subscription for the chunks of a streamed LLM answer",
    wire_type=CallbackWire,
    default=None,
    color="#9b7ede",
)
@dataclass
class LLM_CHUNK_CALLBACK(BaseType):  # noqa: N801 — type names are upper case
    """Subscription value: the callback name an LLM Chunk Event listens under, and how it splits.

    A `BaseType` on `CallbackWire`, of its own like haybale-audio's `AUDIO_CALLBACK`: only
    the `Chunks` inlet of Stream LLM and LLM Conversation, `POOLED[LLM_CHUNK_CALLBACK]`, takes
    it. The node cuts the answer for each listener by the listener's `split`, and sends it
    each chunk: `{"chunk": str, "text": str, "index": int, "last": bool}`.

    Attributes:
        name: Callback event name used for dispatch routing.
        split: What one chunk is for this listener: ``sentence``, ``line``, ``word`` or ``piece``.
    """

    name: str = ""
    split: str = "sentence"
