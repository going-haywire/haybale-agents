# LLM Chunk Event

Triggered for each chunk of an answer Stream LLM or LLM Conversation sends, cut by its Split

Runs its flow once per chunk of the answer Stream LLM (or LLM Conversation) sends, cut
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

## Outlets

- **Listen** · `LLM_CHUNK_CALLBACK` — Subscription for the chunks of a streamed LLM answer
- **Chunk Ready** · `EXEC` — Signal for controlling execution flow between nodes
- **Chunk** · `STRING` — Text data
- **Text so far** · `STRING` — Text data
- **Index** · `INT` — Whole number
- **Last** · `BOOL` — True or False

## Settings

- **Split** (chunking) · default `'sentence'` — What one chunk is: a sentence, a line, a word, or a piece as the server sends it (a few characters). Applies from the next answer

## Reference

- Ports: `listen_callback` (`haybale-agents:type:LLM_CHUNK_CALLBACK`), `chunk_ready` (`haywire-core:type:EXEC`), `chunk` (`haywire-core:type:STRING`), `text` (`haywire-core:type:STRING`), `index` (`haywire-core:type:INT`), `last` (`haywire-core:type:BOOL`)
- Settings: `chunking.split`
