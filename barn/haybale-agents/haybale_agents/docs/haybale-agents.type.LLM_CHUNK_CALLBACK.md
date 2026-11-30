# LLM Chunk Callback

`haybale-agents:type:LLM_CHUNK_CALLBACK` · kind: type

Subscription for the chunks of a streamed LLM answer

## Details

- **wire_type**: `haywire-core:wire:CallbackWire`
- **color**: `#9b7ede`

## Notes

Subscription value: the callback name an LLM Chunk Event listens under.

A `BaseType` on `CallbackWire`, of its own like haybale-audio's `AUDIO_CALLBACK`: only
Stream LLM's `Chunks` inlet, `POOLED[LLM_CHUNK_CALLBACK]`, takes it. Stream LLM's payload for each chunk:
`{"chunk": str, "text": str, "index": int, "last": bool}`.

Attributes:
    name: Callback event name used for dispatch routing.
