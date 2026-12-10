# Stream LLM

Sends a prompt to an LLM endpoint and gives out the answer in chunks while it arrives

Sends a prompt to an LLM endpoint (a server or an agent program) when `Ask` fires, and sends the answer in chunks
to LLM Chunk Events while it arrives.

Connect the `Listen` of one or more LLM Chunk Events to `Chunks`. Each event says what
a chunk is for it (its `Split`: sentence, line, word or piece), and gets the answer cut
that way, chunk by chunk, in order; `Last` marks the final one. So one stream can feed a
voice by sentences and a display by words at once.

`Done` fires once the answer is complete, with the whole answer on `Text`. The
`Endpoint`, `Prompt`, `System`, `Temperature`, `Top P`, `Max tokens`, `Seed`,
`Stop sequences`, `Reasoning effort` and `Image input` (with its `Image` inlet and
`Max image size`) are as on Ask LLM, which also says how a
setting the endpoint does not support is shown. `Usage` and `Thinking` are written
once the answer is complete, as on Ask LLM; the reasoning never goes to the chunks. An
agent program is kept running between calls as on Ask LLM, shared with it, and
`Program` shows its state. No
endpoint picked, or no prompt, is a warning on the card and nothing is asked; a
missing endpoint or a failed call is an error on the node, with the reason, and
stopping the graph ends the call once the graph's stop grace (2 s) is over. Each `Ask`
makes a new call.

A stream is never pooled (ADR 0097): every listener gets every chunk.

## Inlets

- **Ask** · `EXEC` — Signal for controlling execution flow between nodes
- **Prompt** · `STRING` — What to ask the model
- **Chunks** · `POOLED` — The Listen of each LLM Chunk Event: each gets the answer cut by its own Split

## Config

- **Answer** · `PROGRESS`

## Outlets

- **Done** · `EXEC` — Signal for controlling execution flow between nodes
- **Text** · `STRING` — The whole answer, once Done fires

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
- **Answer** (progress) · default `PROGRESS(active=False, fraction=None, label='')`

## Reference

- Ports: `ask` (`haywire-core:type:EXEC`), `prompt` (`haywire-core:type:STRING`), `chunks` (`haybale-core:type:POOLED`), `done` (`haywire-core:type:EXEC`), `text` (`haywire-core:type:STRING`), `progress.main` (`haywire-core:type:PROGRESS`)
- Settings: `settings.system`, `settings.endpoint`, `settings.temperature`, `settings.max_tokens`, `settings.top_p`, `settings.seed`, `settings.stop`, `settings.reasoning_effort`, `settings.use_image`, `settings.max_image_size`, `settings.usage`, `settings.thinking`, `settings.program`, `progress.main`
