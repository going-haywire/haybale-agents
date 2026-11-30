# LLM Chunk Callback

`haybale-agents:type:LLM_CHUNK_CALLBACK` · kind: type

Subscription for the chunks of a streamed LLM answer

## Details

- **wire_type**: `haywire-core:wire:CallbackWire`
- **color**: `#9b7ede`

## Notes

Subscription value: the callback name an LLM Chunk Event listens under, and how it splits.

A `BaseType` on `CallbackWire`, of its own like haybale-audio's `AUDIO_CALLBACK`: only
Stream LLM's `Chunks` inlet, `POOLED[LLM_CHUNK_CALLBACK]`, takes it. Stream LLM cuts
the answer for each listener by the listener's `split`, and sends it each chunk:
`{"chunk": str, "text": str, "index": int, "last": bool}`.

Attributes:
    name: Callback event name used for dispatch routing.
    split: What one chunk is for this listener: ``sentence``, ``line``, ``word`` or ``piece``.
