# LLM Chunk Event

`haybale-agents:node:LlmChunkEventNode` · kind: node

Triggered for each chunk of an answer Stream LLM sends, cut by its Split

## Ports

| id | direction | type | description |
|---|---|---|---|
| `listen_callback` | outlet | `haybale-agents:type:LLM_CHUNK_CALLBACK` | Subscription for the chunks of a streamed LLM answer |
| `chunk_ready` | outlet | `haywire-core:type:EXEC` | Signal for controlling execution flow between nodes |
| `chunk` | outlet | `haywire-core:type:STRING` | Text data |
| `text` | outlet | `haywire-core:type:STRING` | Text data |
| `index` | outlet | `haywire-core:type:INT` | Whole number |
| `last` | outlet | `haywire-core:type:BOOL` | True or False |

## Settings

| name | bag | default | description |
|---|---|---|---|
| `split` | chunking | `'sentence'` | What one chunk is: a sentence, a line, a word, or a piece as the server sends it (a few characters). Applies from the next answer |

## Notes

Runs its flow once per chunk of the answer Stream LLM sends, cut the way `Split` says.

Connect `Listen` to Stream LLM's `Chunks`. `Split` decides what a chunk is for this
listener: a `sentence` (the default, what a voice needs), a `line`, a `word`, or a
`piece` as the server sends it, a few characters. A chunk comes only once it is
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
