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
as on Ask LLM.

What the conversation is doing shows under *Conversation* in the panel; promote any
of these to the card, or to an outlet so the graph can act on it:

- `State`: `new` (no turns yet), `asking` (a turn is under way), `ready` (it holds
  `Turns` turns and waits) or `failed` (the last `Ask` failed: the turn was not kept,
  the conversation is unchanged and the error is on the node).
- `Turns`: how many turns it holds. Every turn is sent again with each `Ask`, so a
  long conversation costs more tokens at every turn: to keep it short, `Reset` from
  the graph at a count of your choice.
- `Program` (an agent program only): `stopped`, `starting` or `running`.

The conversation changes only through what you or the graph do:

- `Reset` ends it: the next `Ask` starts a new one. So does a change of `Endpoint` or
  `System`, or of the endpoint's server, model or program in the Agents editor: the
  earlier turns were made under other instructions or another model.
- A picture is sent only with its own turn: an earlier turn carries `[image]` in its
  place, so a camera loop does not resend every frame it saw. A running agent program
  keeps in mind what it has seen.
- It lives while the studio runs: it is not saved with the graph, so opening the graph
  again starts a new one, and opening it makes no call. To keep one, save `History`
  yourself. Stopping the graph keeps it, and ends a call under way once the graph's
  stop grace (2 s) is over.

An agent program (Claude Code, Codex), sandboxed as on Ask LLM, starts at the first
`Ask` and keeps running between turns, so only that one waits for its start-up. It
stops when the graph stops, on `Reset`, on a change that ends the conversation, when
an `Ask` fails, and when the node is removed. While it is stopped, the next `Ask`
starts it again and sends it the earlier turns first, as one transcript. A server
keeps nothing between calls: it gets every turn with each one.

No endpoint picked, or no prompt, is a warning on the card and nothing is asked.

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
- **State** (settings) · default `'new'` — new: no turns yet; asking: a turn is under way; ready: it holds Turns turns and waits for the next Ask; failed: the last Ask failed, the turn was not kept and the conversation is unchanged. Promote it to config to show it on the card, or to an outlet to read it in the graph
- **Program** (settings) · default `'stopped'` — An agent program's state: stopped, starting or running. While stopped, the next Ask starts it and sends it the earlier turns first, which takes longer and costs their tokens again. Hidden for a server
- **Turns** (settings) · default `0` — The turns the conversation holds, each a prompt and its answer, all sent again with each Ask; Reset, a new Endpoint or System set it to 0. Promote it to an outlet to Reset from the graph at a count, or to config to show it on the card
- **Answer** (progress) · default `PROGRESS(active=False, fraction=None, label='')`

## Reference

- Ports: `ask` (`haywire-core:type:EXEC`), `reset` (`haywire-core:type:EXEC`), `prompt` (`haywire-core:type:STRING`), `chunks` (`haybale-core:type:POOLED`), `done` (`haywire-core:type:EXEC`), `text` (`haywire-core:type:STRING`), `history` (`haybale-core:type:LIST`), `progress.main` (`haywire-core:type:PROGRESS`)
- Settings: `settings.system`, `settings.endpoint`, `settings.temperature`, `settings.max_tokens`, `settings.top_p`, `settings.seed`, `settings.stop`, `settings.reasoning_effort`, `settings.use_image`, `settings.max_image_size`, `settings.usage`, `settings.thinking`, `settings.state`, `settings.program`, `settings.turns`, `progress.main`
