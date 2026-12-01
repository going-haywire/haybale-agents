# Install it and sign in

Install the harness and sign in to it in a terminal, as you would to use it there. Haywire
installs nothing itself. The studio starts the harness from its own `PATH`, so a harness
installed into a folder the studio's `PATH` lacks is not found.

Try it once in the terminal before you add it to the studio: if it answers there, the studio
can start it.

If mise manages your tools, install with mise instead of `npm install -g`
([Installed with mise](#installed-with-mise)).

## OpenCode

1. Install it: see [opencode.ai/docs](https://opencode.ai/docs/), for example
   `npm install -g opencode-ai`.
2. Sign in to a provider with `opencode auth login`, or skip it: without a login OpenCode
   uses its own hosted models, which are free up to a usage limit.
3. Try it: `opencode run "say hello"`.

OpenCode speaks ACP itself (`opencode acp`).

## Claude Code

1. Install Claude Code: see [code.claude.com/docs](https://code.claude.com/docs/en/setup).
2. Sign in: run `claude` once and follow its login, or set `ANTHROPIC_API_KEY` in the
   environment you start the studio from ([Choose a harness](20-choose-a-harness.md) on
   subscriptions).
3. Install its ACP adapter, which the studio starts:
   `npm install -g @agentclientprotocol/claude-agent-acp`.

## Codex

1. Install Codex: see [developers.openai.com/codex](https://developers.openai.com/codex/),
   for example `npm install -g @openai/codex`.
2. Sign in: `codex login`, or set `OPENAI_API_KEY`.
3. Install its ACP adapter: `npm install -g @agentclientprotocol/codex-acp`.

## goose

1. Install goose: see [goose-docs.ai](https://goose-docs.ai/docs/getting-started/installation).
2. Choose its provider and model with `goose configure`.

goose speaks ACP itself (`goose acp`). With its own tools locked, Haywire starts it with a
configuration of its own that keeps your provider and model
([Where it starts](50-where-it-starts.md#its-own-folder)). goose then reads your API key from your
system's keyring; if you keep the key in goose's `secrets.yaml` instead, pass it as an
environment variable of the profile.

## A key the agent needs

The studio passes an agent only a few variables of its own environment (`HOME`, `PATH`,
`USER` and a few more), plus those its profile names. To give an agent an API key, set the key in the
environment you start the studio from, and name it in the profile's *environment variables*.
Haywire stores no key itself.

## Installed with mise

If mise manages your tools, install the harness and its adapter with mise too. With mise's
Node, `npm install -g` puts a package in the folder of one Node version, and the package is
gone once mise moves to a newer Node. mise keeps each tool in a folder of its own:

| Harness | Install it with |
|---|---|
| OpenCode | `mise use -g opencode` |
| Claude Code | `mise use -g claude npm:@agentclientprotocol/claude-agent-acp` |
| Codex | `mise use -g codex npm:@agentclientprotocol/codex-acp` |
| goose | `mise use -g goose-agent` |

Leave out a harness you already have, such as `claude` when mise installs it for you already.
Then open a new terminal, so that its `PATH` holds the new tools, and start the studio from
it. Sign in as the harness's section above says.

A harness installed through mise works when its tool is active in the studio's environment.
*Find agents* does not run a mise shim whose tool is not active, because mise would install
it on its first run; it shows such a harness as *not run*.

Next: [Add the agent in the studio](40-add-the-agent.md).
