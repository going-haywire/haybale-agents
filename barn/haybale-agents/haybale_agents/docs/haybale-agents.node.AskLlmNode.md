# Ask LLM

Sends a prompt to an LLM endpoint and gives out the whole answer

Sends a prompt to an LLM endpoint and gives out the whole answer as `Text`.

Pick the `Endpoint` in the node's settings: an LLM endpoint made under *LLM endpoints* in
the Agents editor, of either kind:

- a **server**: an OpenAI-compatible server such as Ollama, llama-server, LM Studio or
  a hosted API, and a model on it;
- an **agent program**: a program such as Claude Code or Codex and a model it offers,
  so your subscription answers. Each call starts the program sandboxed, with no MCP
  servers and its own tools off, sends the prompt and stops it again; the agent cannot
  reach the studio or the machine, and your own settings for it stay out where its
  recipe can keep them out. A call takes the program's start-up time on top of the
  answer.

The graph stores only the endpoint's name, which each machine resolves to its own
endpoint; a name this machine lacks is an error on the node, never another endpoint.
A chat agent never answers a node.

- `Prompt`: what to ask. An empty prompt asks nothing and gives an empty `Text`.
- `System` (a setting): instructions the model reads first. Promote it to an inlet to
  feed it from the graph, to an outlet to pass it on, or to the card.
- `Temperature` and `Max tokens`: left empty, the server's defaults. An answer cut off
  at `Max tokens` shows a warning on the card. An agent program gets `System` as the
  first part of the prompt.

Each endpoint knows which of these settings it supports (*Features* in its Edit form in
the Agents editor). A setting it does not support is greyed out while empty; set, it
carries a warning on the card as soon as it is set, and it is left out of the request,
so the call still runs; an agent program never takes Temperature
or Max tokens. A setting whose support is unknown is sent: if the server refuses the
request, the error names the setting and where to mark it.

Without an endpoint picked, the node asks nothing and says so on its card.

The node asks again only when the prompt, the instructions, a setting or the endpoint's
server or model (an agent program's program or model) changes: the last answer is kept with the graph, so opening or running a
graph again makes no new call. The answer streams in while the card counts its
characters; stopping the graph ends the call once the graph's stop grace (2 s) is over. A server that cannot be
reached, an error answer, a missing key and no new text for the endpoint's timeout are
errors on the node, with the reason; so are an agent program that is not installed, not
signed in, or silent for the endpoint's timeout. To get the answer in chunks while it arrives, use
Stream LLM.

## Inlets

- **Prompt** · `STRING` — What to ask the model

## Config

- **Answer** · `PROGRESS`

## Outlets

- **Text** · `STRING` — The model's whole answer

## Settings

- **System** (settings) · default `''` — Instructions the model reads before the prompt; promote it to an inlet to feed it from the graph, or to an outlet to pass it on
- **Endpoint** (settings) · default `''` — The LLM endpoint that answers, a server or an agent program, by its name in the Agents editor; resolved on each machine, so a graph from another machine keeps the name
- **Temperature** (settings) · default `None` — How freely the model picks its words; none leaves the server's default
- **Max tokens** (settings) · default `None` — The longest answer, in tokens; none leaves the server's default
- **Answer** (progress) · default `PROGRESS(active=False, fraction=None, label='')`

## Reference

- Ports: `prompt` (`haywire-core:type:STRING`), `text` (`haywire-core:type:STRING`), `progress.main` (`haywire-core:type:PROGRESS`)
- Settings: `settings.system`, `settings.endpoint`, `settings.temperature`, `settings.max_tokens`, `progress.main`
