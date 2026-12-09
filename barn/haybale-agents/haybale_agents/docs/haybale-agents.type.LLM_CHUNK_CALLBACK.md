# LLM Chunk Callback

Subscription for the chunks of a streamed LLM answer

Subscription value: the callback name an LLM Chunk Event listens under, and how it splits.

A `BaseType` on `CallbackWire`, of its own like haybale-audio's `AUDIO_CALLBACK`: only
the `Chunks` inlet of Stream LLM and LLM Conversation, `POOLED[LLM_CHUNK_CALLBACK]`, takes
it. The node cuts the answer for each listener by the listener's `split`, and sends it
each chunk: `{"chunk": str, "text": str, "index": int, "last": bool}`.

Attributes:
    name: Callback event name used for dispatch routing.
    split: What one chunk is for this listener: ``sentence``, ``line``, ``word`` or ``piece``.

## Reference

- wire_type: `haywire-core:wire:CallbackWire`
- color: `#9b7ede`
