# Ask LLM

Sends a prompt to an LLM endpoint and gives out the whole answer

Sends a prompt to an LLM endpoint and gives out the whole answer as `Text`.

Pick the `Endpoint` in the node's settings: an LLM endpoint made under *LLM endpoints* in
the Agents editor, of either kind:

- a **server**: an OpenAI-compatible server such as Ollama, llama-server, LM Studio or
  a hosted API, and a model on it;
- an **agent program**: a program such as Claude Code or Codex and a model it offers,
  so your subscription answers. The program runs sandboxed, with no MCP servers and
  its own tools off; the agent cannot reach the studio or the machine, and your own
  settings for it stay out where its recipe can keep them out. Its first call starts it,
  and it keeps running for the next ones, shared by every Ask LLM and Stream LLM on that
  endpoint; each call opens a fresh, empty session in it, so the agent knows nothing of
  an earlier call. It stops once the last graph that called it stops. A program that
  cannot close a session (Haywire checks at its start) is started for each call instead.

The graph stores only the endpoint's name, which each machine resolves to its own
endpoint; a name this machine lacks is an error on the node, never another endpoint.
A chat agent never answers a node.

- `Prompt`: what to ask. An empty prompt asks nothing and gives an empty `Text`.
- `System` (a setting): instructions the model reads first. Promote it to an inlet to
  feed it from the graph, to an outlet to pass it on, or to the card.
- `Temperature` and `Max tokens`: left empty, the server's defaults. An answer cut off
  at `Max tokens` shows a warning on the card. An agent program gets `System` as the
  first part of the prompt.
- `Top P`: picks only among the likeliest words that together reach this share; empty,
  the server's default. Change it or `Temperature`, rarely both.
- `Seed`: the same seed and request give the same answer, where the server honours it.
- `Stop sequences`: one per line; the answer ends before the first of them the model
  writes.
- `Reasoning effort`: how hard a reasoning model thinks before it answers (none,
  minimal, low, medium, high); default sends nothing.

Three settings the node writes itself:

- `Usage`: the tokens the call took, as the server counts them
  (`prompt=12 completion=80 total=92`, and `reasoning=` where the server gives it);
  empty when it gives no count, as an agent program never does.
- `Thinking`: the model's reasoning before the answer, where the server or the agent
  gives it out; empty otherwise. The panel shows its start on one line; the expand
  button opens all of it.
- `Program` (an agent program only): the endpoint's program, `stopped`, `starting` or
  `running`; every node on that endpoint shows the same.

They stay in the panel; promote one to config to show it on the card, or to an outlet
to use it in the graph.

- `Schema`: a JSON schema of an object (top-level `"type": "object"`). Set, the answer
  also comes out on `Data` as a dict, checked against the schema; `Text` keeps the
  answer as it came. An endpoint that supports structured output keeps the answer to
  the schema; one that does not, an agent program among them, is asked for it in the
  instructions instead, which a model mostly follows. An answer that is not JSON or
  does not fit gives an empty `Data` and a warning on the card saying where it fails;
  the node does not ask again. A schema that is not valid is an error on the node.
  Empty, `Data` is an empty dict.

- `Image input`: on, the node gets an `Image` inlet, and the model looks at the picture
  with the prompt, so a camera frame can be described, classified or counted. The
  picture is sent as JPEG, its longest side shrunk to `Max image size` (1024 pixels by
  default; empty sends it as it is): a model shrinks a larger one itself, so more
  pixels cost upload time, not quality. An empty image sends the prompt alone. Each new
  picture is a new call, paid like any other: to describe a live camera now and then,
  not every frame, let a sample or exec node pass a frame only as often as you want an
  answer.

Each endpoint knows which of these settings it supports (*Features* in its Edit form in
the Agents editor). A setting it does not support is greyed out while empty; set, it
carries a warning on the card as soon as it is set, and it is left out of the request,
so the call still runs; an agent program never takes Temperature, Top P, Max tokens,
Seed, Stop sequences or Reasoning effort. A setting whose support is unknown is sent: if the server refuses the
request, the error names the setting and where to mark it.

Without an endpoint picked, the node asks nothing and says so on its card.

The node asks again only when the prompt, the picture, the instructions, a setting or the endpoint's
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
- **Data** · `DICT` — The answer as a dict when a Schema is set and the answer fits it; else empty

## Settings

- **System** (settings) · default `''` — Instructions the model reads before the prompt; promote it to an inlet to feed it from the graph, or to an outlet to pass it on
- **Endpoint** (settings) · default `''` — The LLM endpoint that answers, a server or an agent program, by its name in the Agents editor; resolved on each machine, so a graph from another machine keeps the name
- **Temperature** (settings) · default `None` — How freely the model picks its words; none leaves the server's default
- **Max tokens** (settings) · default `None` — The longest answer, in tokens; none leaves the server's default
- **Top P** (settings) · default `None` — Picks only among the likeliest words that together reach this share (0.9: the top 90%); none leaves the server's default. Change this or Temperature, rarely both
- **Seed** (settings) · default `None` — The same seed and request give the same answer, where the server honours it; none sends no seed
- **Stop sequences** (settings) · default `''` — One per line: the answer ends before the first of them the model writes, which is left out; empty sends none
- **Reasoning effort** (settings) · default `'default'` — How hard a reasoning model thinks before it answers: more takes longer and costs more tokens; default leaves the server's
- **Image input** (settings) · default `False` — Gives the node an Image inlet: the model looks at the picture with the prompt. Greyed out while the endpoint does not take images
- **Max image size** (settings) · default `1024` — The longest side of the picture sent, in pixels: a larger one is shrunk first. Models shrink large pictures themselves, so more costs upload time, not quality; none sends it as it is
- **Usage** (settings) · default `''` — The tokens the last call took, as the server counts them: prompt=12 completion=80 total=92, and reasoning= where it gives it; empty when it gives no count (an agent program never does). Promote it to config to show it on the card, or to an outlet to read it in the graph
- **Thinking** (settings) · default `''` — The model's reasoning before its last answer, where the server or agent gives it out; empty otherwise. Promote it to config to show it on the card, or to an outlet to pass it on
- **Program** (settings) · default `'stopped'` — The endpoint's agent program, shared by every Ask LLM and Stream LLM that calls it: stopped, starting or running. While it runs, each call opens a fresh, empty session in it and skips the program's start; it stops once the last graph that called it stops. It stays stopped for a program that cannot close a session: each call then starts its own. Hidden for a server
- **Schema** (settings) · default `''` — A JSON schema of an object the answer must fit, given out on Data; empty asks for text only. Promote it to an inlet to feed it from the graph
- **Answer** (progress) · default `PROGRESS(active=False, fraction=None, label='')`

## Reference

- Ports: `prompt` (`haywire-core:type:STRING`), `text` (`haywire-core:type:STRING`), `data` (`haybale-core:type:DICT`), `progress.main` (`haywire-core:type:PROGRESS`)
- Settings: `settings.system`, `settings.endpoint`, `settings.temperature`, `settings.max_tokens`, `settings.top_p`, `settings.seed`, `settings.stop`, `settings.reasoning_effort`, `settings.use_image`, `settings.max_image_size`, `settings.usage`, `settings.thinking`, `settings.program`, `settings.schema`, `progress.main`
