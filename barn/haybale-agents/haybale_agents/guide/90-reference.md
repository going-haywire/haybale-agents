# Reference

## The profiles file

The Agents editor writes `~/.haywire/db/haybale_agents/profiles.toml`, a per-user file a
project cannot override. You can also edit it by hand; the editor keeps your comments and
writes nothing while the file has an error.

```toml
[agents.opencode]
label = "OpenCode"
program = "opencode"            # a program Haywire has a recipe for: opencode, claude, codex or goose
sandboxed = true                # false: Open; then volume = … may name where it starts
# path = "/opt/bin/opencode"    # only when it is installed outside the studio's PATH
principal = "chat-opencode"     # a roster agent principal
env = []                        # names of variables to pass from the studio's environment
local_only = true               # only sessions on the studio's machine may write
model = "opencode/big-pickle"   # the model chosen in the chat (written by the chat)

[agents.gemini]
label = "Gemini CLI"
command = ["gemini", "--acp"]   # another program: the first item is looked up on PATH
sandboxed = false               # always: another program is Open
principal = "chat-gemini"
# volume = "haywire-core:volume:project"   # left out: its own folder
```

- **`program`**: Haywire knows the program's command, so the command and the sandbox
  cannot disagree. `sandboxed` is `true` when left out.
- **`path`**: the program's executable, when it is not on the studio's `PATH`. Only the
  executable changes; the arguments stay Haywire's.
- **`command`**: another program's command, instead of `program`. Such an agent is Open:
  `sandboxed = true` with `command` is an error, and so is `path`.
- **`volume`**: only for an Open agent. Left out, the agent starts in its own folder,
  `~/.haywire/db/haybale_agents/volumes/<name>`. A profile that names
  `haybale-agents:volume:<name>`, as earlier versions did for that folder, also starts there.
- **`env`** cannot name a variable the program's recipe sets itself while it is sandboxed.
- **The format before this one** (`recipe`, `own_tools`, `model_runs`, `model_by`) is
  refused, with a message for each profile that says what to change: `recipe` and
  `own_tools` become `program` and `sandboxed`, the command of a program goes, and
  `model_runs` and `model_by`, which had no function, go too.

## LLM endpoints

The same file holds the LLM endpoints that *Ask LLM*, *Stream LLM* and *LLM Conversation* call,
`[endpoints.<name>]`, of two kinds. Add them with *Add* under *LLM endpoints*: the wizard
asks for the kind first.

- **A server:** `base_url`, `model`, and `key_env`, the name of the variable that holds
  its key.
- **An agent program:** `program` (one of the recipes), `model` (one the agent offers; the
  form reads them by starting the program once, with no prompt), and `path` and `env` as
  for an agent. So a Claude Code or Codex subscription answers a graph.

Ask LLM and Stream LLM keep an agent program running between calls: one per endpoint,
shared by every node that calls it, started by the first call and stopped once the last
graph that called it stops (or the studio exits). Each call opens a fresh, empty session
in it, sends the prompt and closes the session, so a call knows nothing of an earlier one;
calls of several nodes run side by side. A cancelled or failed call closes only its own
session; a program that exits fails the calls it was answering, and the next call starts
it again. A program that does not offer `session/close` is started for each call instead.
The nodes' *Program* shows its state: `stopped`, `starting` or `running`. Each session
gets:

- **No MCP servers**, not even the Farmhand bridge: it cannot reach the studio, and it has
  no principal.
- **Its own tools off**, by its recipe, in its own folder, always. A permission request it
  sends anyway is refused: a node has nobody to ask.
- **None of your own settings for it**, where its recipe can keep them out: for Claude Code
  your settings, CLAUDE.md files and memory (`settingSources` empty); for OpenCode the
  Claude Code files it would read and a project's config. OpenCode's own global
  `AGENTS.md`, and Codex's and goose's own instructions, are not cut yet.
- **No sampling settings or token limit**: ACP has none, so the node greys out
  *Temperature*, *Top P*, *Max tokens*, *Seed*, *Stop sequences* and *Reasoning effort*, or,
  when set, leaves them out and says so on its card. The agent's thoughts come out on
  *Thinking*; ACP gives no token counts, so *Usage* stays empty. A picture on the node's
  *Image* inlet goes as an image block when the program takes images. *System* goes first in the prompt,
  and with a *Schema* the request to answer in it.
- **Its log:** `~/.haywire/db/haybale_agents/logs/<name>.node.log`.

A chat agent never answers a node; a node that names one shows an error.

### What an endpoint supports

Each endpoint keeps a feature table: *Features* in its form, one line in its row. Each
feature is *Yes*, *No* or *?* (unknown): `temperature`, `top_p`, `max_tokens`, `seed`, `stop`,
`reasoning_effort`, `structured_output`, `image_input`, `embeddings`.

- **Read for you, at no cost in tokens**: an agent program's start says whether it takes
  images; Ollama tells a model's abilities, LM Studio its type, OpenRouter its parameters
  and inputs. OpenAI, vLLM and llama.cpp tell nothing, so their features stay unknown.
  A server's features are read when its model is set, and again with the refresh button.
- **You correct a row** with its toggle; it then says *you set this*, and reading again
  leaves it alone. Back to *?* hands it to the next read.
- **An agent program never takes** Temperature, Top P, Max tokens, Seed, Stop sequences,
  Reasoning effort,
  Structured output or Embeddings: ACP cannot carry them, so those rows are fixed.

A node checks its settings against its endpoint when the graph opens and whenever you
change its Endpoint or one of these settings (Temperature, Top P, Max tokens, Seed, Stop
sequences, Reasoning effort, Schema, Image input); no run needed. *No*: the setting is
greyed out while empty; set, it stays editable so you can clear it, and the card warns
that it is not sent. When the node runs, such a setting is left out and the call still
runs. *?*: it is sent; if the server refuses the request, the error names the setting
and where to mark it. A change in the Agents editor reaches a node at its next setting
change or run.

*Structured output* (Ask LLM's *Schema*) is the exception to *No*: the schema goes into
the instructions instead, so it is never greyed out, and the card says so. With *Yes* or
*?* it is sent as `response_format` (`json_schema`), which OpenAI, Ollama, LM Studio, vLLM
and llama.cpp honour. Either way Ask LLM reads the answer, checks it against the schema
and gives it out on *Data*; an answer that is not JSON or does not fit gives an empty
*Data* and a warning that says where, and the node does not ask again.

### Embeddings

*Embed Text* asks a server endpoint's `/v1/embeddings` for the vector of a text, and
*Cosine Similarity* compares two vectors (1 alike, 0 unrelated, -1 opposite). A chat
model does not embed: add an endpoint of its own whose model is an embedding model, such
as Ollama with `nomic-embed-text` (`ollama pull nomic-embed-text`) or OpenAI with
`text-embedding-3-small`, beside the one the chat nodes use. Its *Embeddings* feature
decides:

- *Yes*: the node asks. Ollama and LM Studio say which of their models embed.
- *?*: the node asks; if the server refuses, the error says Embeddings may be why and where
  to mark it.
- *No*, or an agent program: the node's picker leaves it out, and a graph that names it
  shows an error on the node, before any call.

Vectors of different models do not compare, so keep one embedding endpoint for texts
you mean to compare.

In the file it is a sub-table; a feature left out is unknown, and an older file without the
table has every feature unknown:

```toml
[endpoints.qwen-local.features]
temperature = true
image_input = false
owner = ["image_input"]   # the values you set; reading again leaves them alone
```

### Pictures

Turn on *Image input* on Ask LLM, Stream LLM or LLM Conversation and the node gets an *Image* inlet: the
model looks at the picture with the prompt, so a camera frame from a vision graph can be
described, classified or counted. The endpoint's *Image input* feature decides as for any
other setting: *No* greys the switch out, and a node that has it on anyway sends the
prompt alone and says so on its card; *?* sends the picture, and a refusal names it.

- **How it is sent**: as JPEG (quality 85), its longest side shrunk to *Max image size*
  (1024 pixels by default; empty sends it as it is). Every API the nodes call takes JPEG:
  a server gets an `image_url` part with a `data:image/jpeg;base64,…` URL, an agent program
  an ACP image block. A model shrinks a large picture itself (to about 1500–2000 pixels on
  hosted models, often under 1000 on local ones), so more pixels cost upload time, not
  quality. Transparency is laid on white.
- **What it costs**: Ask LLM keeps its answer while the picture stays the same, so a still
  frame asks once. Each new picture is a new call, paid like any other, so a camera
  running at 30 frames a second asks 30 times a second. Pass a frame on only as often as
  you want an answer, with a sample or exec node before the LLM node.

### What a node sends and gets back

The node's settings go out under the request's own names: *Top P* as `top_p`, *Seed* as
`seed`, *Stop sequences* (one per line) as `stop`, *Reasoning effort* as `reasoning_effort`
(*default* sends none). Each call also asks for the token counts
(`stream_options.include_usage`); a server that refuses that option is asked again once
without it.

After each call the node writes two settings of its own:

- **Usage**: the tokens the call took, `prompt=12 completion=80 total=92`, with
  `reasoning=` where the server counts it; empty when it gives no count.
- **Thinking**: the model's reasoning before the answer, where the server gives it out
  (`reasoning_content`, or `reasoning` on Ollama and OpenRouter) or the agent sends its
  thoughts; empty otherwise. The panel shows its start on one line; the expand button
  opens all of it, with *Copy*.

Both stay in the panel; promote one to config to show it on the card, or to an outlet to
use it in the graph. Writing them asks nothing again.

### A conversation

Ask LLM and Stream LLM forget each call. *LLM Conversation* remembers: each *Ask* sends
*Prompt* as the next turn, with every earlier turn, and *History* gives the turns out.

What it is doing shows under *Conversation* in the node's panel; promote any of these to
the card, or to an outlet so the graph can act on it:

- **State**: `new` (no turns yet), `asking`, `ready` (holds *Turns* turns and waits) or
  `failed` (the last Ask failed; the turn was not kept and the error is on the node).
- **Turns**: how many turns it holds. Each is sent again with every Ask, so it costs
  tokens at every turn: to keep a conversation short, fire *Reset* from the graph at a
  count of your choice.
- **Program** (an agent program only): `stopped`, `starting` or `running`.

It changes only through what you or the graph do:

- **It ends** on *Reset*, and when *Endpoint* or *System* changes, or the endpoint's
  server, model or program does. Not when the graph stops.
- **It lives in the studio's memory** only. It is not saved with the graph; save
  *History* yourself to keep it.
- **Pictures**: only the turn's own picture is sent; an earlier turn carries `[image]`.
- **An agent program** starts at the first Ask and keeps running between turns, so only
  that one waits for its start-up. It stops when the graph stops, on *Reset*, on a change
  that ends the conversation, when an Ask fails and when the node is removed; the next
  Ask starts it again and sends it the earlier turns first, as one transcript.

## What the agent gets

- **Its environment:** `HOME`, `PATH`, `USER`, `LOGNAME`, `SHELL`, `TERM`, the variables the
  profile names, `FARMHAND_PRINCIPAL`, and, sandboxed, those its recipe sets.
- **Its MCP servers:** the Farmhand bridge, and nothing else. Sandboxed, not those of your
  own settings for the program either. Open, more servers go into the program's own
  settings.
- **Its log:** its stderr goes to `~/.haywire/db/haybale_agents/logs/<name>.log`.
- **Recipe files:** a sandboxed goose's configuration lives in
  `~/.haywire/db/haybale_agents/recipes/<name>/`.

## What *Add an agent* runs

| Program | Version | Sign-in | Command it starts |
|---|---|---|---|
| OpenCode | `opencode --version` | `opencode auth list` | `opencode acp` |
| Claude Code | `claude --version`, and the adapter's `package.json` | `claude auth status` | `claude-agent-acp` |
| Codex | `codex --version`, and the adapter's `package.json` | `codex login status` | `codex-acp` |
| goose | `goose --version` | — (no login) | `goose acp` |

Claude Code and Codex speak ACP through an adapter. Their recipes were checked with an
adapter version, so the list shows the adapter's version, read from its `package.json`:
the adapter is looked for, never run.

It installs nothing: it never runs `npx` or `uvx`, nor a mise shim whose tool is not
active, nor anything that resolves to aqua or pkgx. Every command runs with mise offline,
in an empty folder, with the environment the agent would get, with 15 s each, four
programs at a time. It reads no credential file and keeps of a status answer only whether
and how the program is signed in.
