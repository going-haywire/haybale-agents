# Stream LLM

`haybale-agents:node:StreamLlmNode` · kind: node

Sends a prompt to an LLM endpoint and gives out the answer in chunks while it arrives

## Ports

| id | direction | type | description |
|---|---|---|---|
| `ask` | inlet | `haywire-core:type:EXEC` | Signal for controlling execution flow between nodes |
| `prompt` | inlet | `haywire-core:type:STRING` | What to ask the model |
| `advanced` | inlet | `haywire-core:type:FOLD` | Hides or shows the ports inside it |
| `system` | inlet | `haywire-core:type:STRING` | Instructions the model reads before the prompt |
| `chunks` | inlet | `haybale-core:type:POOLED` | The Listen of each LLM Chunk Event: every one gets each chunk |
| `progress.main` | config | `haywire-core:type:PROGRESS` |  |
| `done` | outlet | `haywire-core:type:EXEC` | Signal for controlling execution flow between nodes |
| `text` | outlet | `haywire-core:type:STRING` | The whole answer, once Done fires |

## Settings

| name | bag | default | description |
|---|---|---|---|
| `endpoint` | settings | `''` | The LLM endpoint that answers, by its name in the Agents editor; resolved on each machine, so a graph from another machine keeps the name |
| `temperature` | settings | `None` | How freely the model picks its words; none leaves the server's default |
| `max_tokens` | settings | `None` | The longest answer, in tokens; none leaves the server's default |
| `split` | stream | `'sentence'` | What one chunk is: a sentence, a line, a word, or a piece as the server sends it (a few characters) |
| `main` | progress | `PROGRESS(active=False, fraction=None, label='')` |  |

## Notes

Sends a prompt to an LLM endpoint when `Ask` fires, and sends the answer in chunks
to LLM Chunk Events while it arrives.

Connect the `Listen` of one or more LLM Chunk Events to `Chunks`: each one's flow runs
once per chunk, in order, with the chunk, the text so far and `Last` on the final one. `Split` decides
what a chunk is: a `sentence` (the default, what a voice needs), a `line`, a `word`,
or a `piece` as the server sends it, a few characters. Every chunk ends with its
white space, so the chunks joined are the answer; the last chunk holds what is left
and may be empty.

`Done` fires once the answer is complete, with the whole answer on `Text`. The
`Endpoint`, `Prompt`, `System`, `Temperature` and `Max tokens` are as on Ask LLM; a
missing endpoint or a failed call is an error on the node, with the reason, and
stopping the graph ends the call once the graph's stop grace (2 s) is over. Each `Ask` makes a new call.

A stream is never pooled (ADR 0097): every listener gets every chunk, so one can speak
the sentences while another shows them.
