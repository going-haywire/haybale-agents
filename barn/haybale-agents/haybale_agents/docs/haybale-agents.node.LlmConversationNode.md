# LLM Conversation

A conversation with an LLM endpoint: each Ask is a turn that remembers the earlier ones

A conversation with an LLM endpoint (a server or an agent program): each `Ask` sends
`Prompt` as the next turn, and the model answers knowing the earlier turns.

Ask LLM and Stream LLM forget each call; this node remembers. Each `Ask` is a new,
paid call, even with the same prompt as before. `Done` fires once the answer is
complete, with this turn's answer on `Text` and the turns so far on `History`: a list,
oldest first, of `{"role": "user", "text": …}` and `{"role": "assistant", "text": …}`.
Connect the `Listen` of LLM Chunk Events to `Chunks` to get the answer in chunks
while it arrives, as on Stream LLM.

The `Endpoint`, `Prompt`, `System`, `Temperature`, `Top P`, `Max tokens`, `Seed`,
`Stop sequences`, `Reasoning effort` and `Image input` (with its `Image` inlet and
`Max image size`) are as on Ask LLM, which also says how a setting the endpoint does
not support is shown. `Usage` and `Thinking` are written once the answer is complete,
as on Ask LLM, and `Turns` says how many turns the conversation keeps.

- `Turns kept` (20 by default): how many earlier turns go with each call; empty keeps
  them all. Every turn kept is sent again at each call, so a long conversation costs
  more tokens at every turn.
- `Reset` ends the conversation: the next `Ask` starts a new one. So does a change
  of `Endpoint` or `System`, or of the endpoint's server, model or program in the
  Agents editor: the earlier turns were made under other instructions or another model.
- A picture is sent only with its own turn: an earlier turn carries `[image]` in its
  place, so a camera loop does not resend every frame it saw. An agent program that
  stays open keeps in mind what it has seen.

The conversation lives while the studio runs: it is not saved with the graph, so
opening the graph again starts a new one, and opening it makes no call. To keep a
conversation, save `History` yourself. Stopping the graph keeps the conversation and
ends a call under way once the graph's stop grace (2 s) is over.

An agent program (Claude Code, Codex) stays open between turns, sandboxed as on Ask
LLM, so only the first turn waits for its start-up. It stops after `Keep open (s)`
(300 by default) without a turn, when the graph stops, on `Reset`, and when the node
is removed; the next turn starts it again and sends it the earlier turns first. Once
it holds twice the `Turns kept`, it starts again with the turns kept, so its memory
follows the same limit. A server keeps nothing between calls: it gets the turns kept
with each one.

No endpoint picked, or no prompt, is a warning on the card and nothing is asked; a
missing endpoint or a failed call is an error on the node, with the reason, and the
failed turn is not kept.

## Inlets

- **Ask** · `EXEC` — Send Prompt as the next turn
- **Reset** · `EXEC` — End the conversation: the next Ask starts anew
- **Prompt** · `STRING` — What to say this turn
- **Chunks** · `POOLED` — The Listen of each LLM Chunk Event: each gets the answer cut by its own Split

## Config

- **Answer** · `PROGRESS`

## Outlets

- **Done** · `EXEC` — Signal for controlling execution flow between nodes
- **Text** · `STRING` — This turn's whole answer, once Done fires
- **History** · `LIST` — The turns kept, oldest first: {"role": "user" or "assistant", "text": …} each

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
- **Turns kept** (settings) · default `20` — How many earlier turns (a prompt and its answer) go with each call; none keeps them all. More turns cost more tokens at every call
- **Keep open (s)** (settings) · default `300` — How long an agent program stays open with no turn, in seconds; none keeps it open until the graph stops, 0 stops it after each turn. Shown only for an agent program
- **Turns** (settings) · default `0` — The turns the conversation keeps now; Reset, a new Endpoint or System set it to 0. Promote it to config to show it on the card, or to an outlet to read it in the graph
- **Answer** (progress) · default `PROGRESS(active=False, fraction=None, label='')`

## Reference

- Ports: `ask` (`haywire-core:type:EXEC`), `reset` (`haywire-core:type:EXEC`), `prompt` (`haywire-core:type:STRING`), `chunks` (`haybale-core:type:POOLED`), `done` (`haywire-core:type:EXEC`), `text` (`haywire-core:type:STRING`), `history` (`haybale-core:type:LIST`), `progress.main` (`haywire-core:type:PROGRESS`)
- Settings: `settings.system`, `settings.endpoint`, `settings.temperature`, `settings.max_tokens`, `settings.top_p`, `settings.seed`, `settings.stop`, `settings.reasoning_effort`, `settings.use_image`, `settings.max_image_size`, `settings.usage`, `settings.thinking`, `settings.turns_kept`, `settings.keep_open`, `settings.turns`, `progress.main`
