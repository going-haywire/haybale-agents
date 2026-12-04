# Stream LLM

Sends a prompt to an LLM endpoint or agent and gives out the answer in chunks while it arrives

Sends a prompt to an LLM endpoint or a sandboxed agent when `Ask` fires, and sends the answer in chunks
to LLM Chunk Events while it arrives.

Connect the `Listen` of one or more LLM Chunk Events to `Chunks`. Each event says what
a chunk is for it (its `Split`: sentence, line, word or piece), and gets the answer cut
that way, chunk by chunk, in order; `Last` marks the final one. So one stream can feed a
voice by sentences and a display by words at once.

`Done` fires once the answer is complete, with the whole answer on `Text`. The
`Endpoint` (an LLM endpoint or a sandboxed agent), `Prompt`, `System`, `Temperature` and
`Max tokens` are as on Ask LLM; a missing endpoint or agent, an Open agent, or a failed call is an error on the node, with the reason, and
stopping the graph ends the call once the graph's stop grace (2 s) is over. Each `Ask`
makes a new call.

A stream is never pooled (ADR 0097): every listener gets every chunk.

## Inlets

- **Ask** · `EXEC` — Signal for controlling execution flow between nodes
- **Prompt** · `STRING` — What to ask the model
- **Advanced** · `FOLD` — Hides or shows the ports inside it
- **System** · `STRING` — Instructions the model reads before the prompt
- **Chunks** · `POOLED` — The Listen of each LLM Chunk Event: each gets the answer cut by its own Split

## Config

- **Answer** · `PROGRESS`

## Outlets

- **Done** · `EXEC` — Signal for controlling execution flow between nodes
- **Text** · `STRING` — The whole answer, once Done fires

## Settings

- **Endpoint** (settings) · default `''` — The LLM endpoint or sandboxed agent that answers, by its name in the Agents editor; resolved on each machine, so a graph from another machine keeps the name
- **Temperature** (settings) · default `None` — How freely the model picks its words; none leaves the server's default
- **Max tokens** (settings) · default `None` — The longest answer, in tokens; none leaves the server's default
- **Answer** (progress) · default `PROGRESS(active=False, fraction=None, label='')`

## Reference

- Ports: `ask` (`haywire-core:type:EXEC`), `prompt` (`haywire-core:type:STRING`), `advanced` (`haywire-core:type:FOLD`), `system` (`haywire-core:type:STRING`), `chunks` (`haybale-core:type:POOLED`), `done` (`haywire-core:type:EXEC`), `text` (`haywire-core:type:STRING`), `progress.main` (`haywire-core:type:PROGRESS`)
- Settings: `settings.endpoint`, `settings.temperature`, `settings.max_tokens`, `progress.main`
