# Haybale Agents

## Chat with an agent

The **Chat** tab in the studio's aside talks to an agent harness over the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP v1): OpenCode, goose, the Claude
or Codex adapters, or any other ACP agent. The agent reaches the studio only through the
Farmhand bridge, which the chat hands it as its one MCP server, as the agent principal its
profile names. For now the tab is for admins only, and it runs one agent.

Write the profile by hand into `~/.haywire/db/haybale_agents/profiles.toml`:

```toml
[agents.opencode]
label = "OpenCode"
command = ["opencode", "acp"]   # the first item is looked up on PATH
principal = "chat-opencode"     # haywire user add chat-opencode --agent --tier edit
env = []                        # names of variables to pass from the studio's environment
```

The agent starts in its own volume, `haybale-agents:volume:<name>` (see the Volumes editor).
It gets a trimmed environment: `HOME`, `PATH`, `USER`, `LOGNAME`, `SHELL`, `TERM`, the
variables the profile names, and `FARMHAND_PRINCIPAL`. Its stderr goes to
`~/.haywire/db/haybale_agents/logs/<name>.log`.

What to keep in mind:

- **The principal's tier is the boundary, and only with authentication on.** With
  authentication off (the default) every caller of the studio is admin, so the agent can use
  every studio tool; the chat says so.
- **Permission cards are the agent's courtesy.** The chat shows each request with the agent's
  own options and never answers one for you, but an agent decides what it asks about.
- **The agent's own tools are the harness's.** Its shell, file and web tools work outside the
  studio, starting in its volume; lock them down in the harness's own configuration.
- **Anything the agent reads can carry instructions** (graphs, component source, web pages):
  prompt injection is not solved.

<!-- marketstall:share-url:start -->
Always the latest (tracks the current branch):

```sh
https://github.com/going-haywire/haybale-agents/blob/master/marketstall.toml
```

Frozen to this version:

```sh
https://github.com/going-haywire/haybale-agents/blob/v0.0.1/marketstall.toml
```
<!-- marketstall:share-url:end -->

Local library for haybale-agents project

## States
- **Chat** — The chats with agents: each agent process, its session and its transcript

## Editors
- **Chat** — Chat with an agent; it reaches the studio through the Farmhand bridge.
