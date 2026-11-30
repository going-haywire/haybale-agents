# LLM Chunk Event

`haybale-agents:node:LlmChunkEventNode` · kind: node

Triggered for each chunk of an answer Stream LLM sends

## Ports

| id | direction | type | description |
|---|---|---|---|
| `listen_callback` | outlet | `haybale-agents:type:LLM_CHUNK_CALLBACK` | Subscription for the chunks of a streamed LLM answer |
| `chunk_ready` | outlet | `haywire-core:type:EXEC` | Signal for controlling execution flow between nodes |
| `chunk` | outlet | `haywire-core:type:STRING` | Text data |
| `text` | outlet | `haywire-core:type:STRING` | Text data |
| `index` | outlet | `haywire-core:type:INT` | Whole number |
| `last` | outlet | `haywire-core:type:BOOL` | True or False |

## Notes

Runs its flow once per chunk of the answer Stream LLM sends.

Connect `Listen` to Stream LLM's `Chunks`. The chunks arrive in order, and every one
of them: a stream is never pooled (ADR 0097), since a flow that got only some chunks
would read broken text. While the flow runs behind, the chunks wait.

Outputs:
    chunk_ready: Control flow when a chunk arrives
    chunk: The new text, with its trailing white space; the last chunk may be empty
    text: The answer so far, this chunk included
    index: The chunk's number, from 0
    last: True on the final chunk of the answer
