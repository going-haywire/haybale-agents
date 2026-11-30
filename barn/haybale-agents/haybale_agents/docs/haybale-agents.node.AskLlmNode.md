# Ask LLM

`haybale-agents:node:AskLlmNode` · kind: node

Sends a prompt to an LLM endpoint and gives out the whole answer

## Ports

| id | direction | type | description |
|---|---|---|---|
| `prompt` | inlet | `haywire-core:type:STRING` | What to ask the model |
| `advanced` | inlet | `haywire-core:type:FOLD` | Hides or shows the ports inside it |
| `system` | inlet | `haywire-core:type:STRING` | Instructions the model reads before the prompt |
| `progress.main` | config | `haywire-core:type:PROGRESS` |  |
| `text` | outlet | `haywire-core:type:STRING` | The model's whole answer |

## Settings

| name | bag | default | description |
|---|---|---|---|
| `endpoint` | settings | `''` | The LLM endpoint that answers, by its name in the Agents editor; resolved on each machine, so a graph from another machine keeps the name |
| `temperature` | settings | `None` | How freely the model picks its words; none leaves the server's default |
| `max_tokens` | settings | `None` | The longest answer, in tokens; none leaves the server's default |
| `main` | progress | `PROGRESS(active=False, fraction=None, label='')` |  |

## Notes

Sends a prompt to an LLM endpoint and gives out the whole answer as `Text`.

Pick the `Endpoint` in the node's settings: an LLM endpoint made in the Agents editor
(an OpenAI-compatible server such as Ollama, llama-server, LM Studio or a hosted API, and
a model on it). The graph stores only its name, which each machine resolves to its own
endpoint; a name this machine lacks is an error on the node, never another endpoint.

- `Prompt`: what to ask. An empty prompt asks nothing and gives an empty `Text`.
- `System`: instructions the model reads first (under *Advanced*).
- `Temperature` and `Max tokens`: left empty, the server's defaults. An answer cut off
  at `Max tokens` shows a warning on the card.

The node asks again only when the prompt, the instructions, a setting or the endpoint's
server or model changes: the last answer is kept with the graph, so opening or running a
graph again makes no new call. The answer streams in while the card counts its
characters; stopping the graph ends the call once the graph's stop grace (2 s) is over. A server that cannot be
reached, an error answer, a missing key and no new text for the endpoint's timeout are
errors on the node, with the reason. To get the answer in chunks while it arrives, use
Stream LLM.
