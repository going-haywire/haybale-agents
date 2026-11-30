# Haybale Agents

## Chat with agents

The **Chat** tab in the studio's aside talks to agent harnesses over the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP v1): OpenCode, goose, the Claude
or Codex adapters, or any other ACP agent. An agent reaches the studio only through the
Farmhand bridge, which the chat hands it as its one MCP server, as the agent principal its
profile names. Several agents can run at once, one sub-tab each, to try them side by side.

### Setting an agent up (an admin)

1. **Install the harness and sign in to it** as you would in a terminal. Extra tools or MCP
   servers for it go into the harness's own configuration.
2. **Create its principal** in *Accounts* (account menu), kind *agent*, or
   `haywire user add chat-opencode --agent --tier edit`. The tier caps what the agent may do
   in the studio.
3. **Add the profile** in the **Agents** editor (left bar): name, label, command, principal,
   the environment variables it passes, the volume it starts in, what its own tools are,
   whether only sessions on the studio's machine may write to it, and where its model runs.
   *Find agents* (the search button) fills most of it in from a harness it finds.
4. **Start it** from its row. Its chat opens in the Chat tab: on a new conversation the first
   time, and after that on the picker, to start a new one or continue one (below).

The Agents editor writes `~/.haywire/db/haybale_agents/profiles.toml`, a per-user file that a
project cannot override. It can also be written by hand; the editor keeps its comments, and
writes nothing while the file has an error:

```toml
[agents.opencode]
label = "OpenCode"
command = ["opencode", "acp"]   # the first item is looked up on PATH
principal = "chat-opencode"     # a roster agent principal
env = []                        # names of variables to pass from the studio's environment
# volume = "haywire-core:volume:project"   # left out: its own volume
own_tools = "open"              # open / locked / sandboxed: your declaration
local_only = true               # only sessions on the studio's machine may write
model_runs = "provider"         # local (this machine) / provider (a provider's servers)
model_by = "OpenCode Zen"       # who runs it, in words
```

Without `volume` the agent starts in its own volume, `haybale-agents:volume:<name>` (see the
Volumes editor). It gets a trimmed environment: `HOME`, `PATH`, `USER`, `LOGNAME`, `SHELL`,
`TERM`, the variables the profile names, and `FARMHAND_PRINCIPAL`. Its stderr goes to
`~/.haywire/db/haybale_agents/logs/<name>.log`.

`model_runs` and `model_by` are your declaration of where the model runs, shown on the
agent's row; left out, the row says *not stated*.

### Conversations

Every conversation is stored from its first prompt, in
`~/.haywire/db/haybale_agents/conversations/<id>.json`: yours alone (`0600`), kept across
projects and studio runs, and shared by everyone who sees the agent. A chat shows one
conversation at a time.

- **The picker** (the history button in the chat's header, admins only) starts a new
  conversation or continues a stored one, the open project's first; *Show all* lists the
  others. Continuing stops the open conversation, which stays stored, and asks first while a
  turn runs or when the conversation was had in another project. Until an admin picks, only
  admins see the chat.
- **The list in the Agents editor.** Under each agent's row, `▸ n conversations` unfolds the
  same list as the picker, the open project's first, with *Show all*. Each conversation can be
  continued (▶, which starts the agent on it and opens its chat, asking first as the picker
  does), copied as Markdown, renamed in place and deleted. *open* marks the one its chat shows.
  LLM endpoints have no conversations and no line. A line after the last agent lists the
  conversations whose profile is gone (removed from the file by hand), for copy and delete.
- **Picking up.** Continued, the agent picks up its own session where it can: `session/resume`,
  else `session/load`. An agent that offers neither, or no longer has the session, or a
  profile that now starts another harness, starts fresh: the transcript is shown, a warning
  says the agent does not know it, and the new session is the one picked up next time.
- **Its name** is the one an admin gave (the pencil in the header or in the list), else the title the agent
  reported, else the first line of the first prompt.
- **Closing a chat** keeps its conversation. **Deleting** one (the picker or the list, admins)
  removes it for everyone, and stops its agent first if its chat shows it; **deleting an agent** deletes its conversations too, in every project, and
  says how many. Neither deletes the agent's own copy of its sessions, in the harness's data.
- **One studio at a time.** Every studio of yours shares the folder; the last write wins. A
  file written by a newer haybale-agents is left in place and not shown; one that cannot be
  read is renamed to `<id>.unreadable-<time>.json`, and the picker says so.
- **What a transcript holds** is what the chat shows, tool input and output included, so it
  may hold whatever the agent read. There is no size or age limit.

### Finding agents

*Find agents* in the Agents editor lists the harnesses it knows and what it finds of each:
whether it is installed and its version, whether it is signed in, whether it can start (Claude
Code and Codex need their ACP adapters, `claude-agent-acp` and `codex-acp`), and where its model
runs. *Use* on a row opens *Add an agent* filled in: the command, a principal named
`chat-<name>` (create it in Accounts if it is not there), the harness's key variables the
studio has, and where the model runs. You check it and save it; the search writes nothing.

| Harness | Version | Sign-in | Command filled in |
|---|---|---|---|
| OpenCode | `opencode --version` | `opencode auth list` | `opencode acp` |
| goose | `goose --version` | — (no login) | `goose acp` |
| Claude Code | `claude --version` | `claude auth status` | `claude-agent-acp` |
| Codex | `codex --version` | `codex login status` | `codex-acp` |
| Gemini CLI | `gemini --version` | — | `gemini --acp` |
| Cline | `cline --version` | — | `cline --acp` |
| fast-agent | — (only whether it is installed) | — | `fast-agent-acp` |
| GitHub Copilot CLI | `copilot --version` | — | `copilot --acp` |
| Kimi Code | `kimi --version` | — | `kimi acp` |
| Qwen Code | `qwen --version` | — | `qwen --acp` |
| Cursor | `cursor-agent --version` | `cursor-agent status --format json` | `cursor-agent acp` |

What the search runs, and what it never does:

- **It installs nothing.** It never runs `npx` or `uvx`; a harness counts only when it is
  installed. A mise shim runs only through the real binary `mise which` names: mise's *lazy*
  tools install themselves the first time they run, so a shim whose tool is not active is
  listed as *not run*. So is anything that resolves to aqua or pkgx, or a script that starts
  through `npx`, `uvx` or `pkgx`. Every command runs with mise offline.
- **Each command has 15 s**, four harnesses at a time, off the studio's UI; one that does not
  answer is shown as *no answer*, and its process group is killed. Closing the dialog stops
  the search the same way.
- **It runs in an empty folder** with the environment the agent would get (the trimmed set and
  the harness's key variables the studio has), so what it reports is what the agent sees, and
  a project's own config cannot change it.
- **It reads no credential file**, and keeps of a status command's answer only whether the
  harness is signed in and how, never an account or e-mail address. Where the model runs comes
  from that answer and one named key of the harness's own config: OpenCode's `model` (and that
  provider's `baseURL`), goose's `GOOSE_PROVIDER`, Codex's `model_provider`. It does not check
  that a local server (Ollama, LM Studio, llama-server) is running; the agent finds out when it
  starts.
- **It sends nothing over the network itself**; a harness's own status command may, to refresh
  a login, say.
- **Claude Code and a claude.ai subscription:** Anthropic's terms restrict claude.ai login in
  third-party apps; an API key (`ANTHROPIC_API_KEY`) is the documented path. The Claude row says
  so; the choice is yours.

### Who sees what

- **An agent counts as its principal's tier**, read live from the roster; one whose own tools
  are `open` counts as at least `edit`, since a shell holds the machine's authority.
- **A user sees an agent's sub-tab** when their tier is at least the agent's, compared at every
  redraw, so a demotion takes effect at the next one. Everyone who sees it may write to it,
  unless the profile is *local only* and their browser is on another machine.
- **Starting, stopping and closing** are an admin's acts. An agent whose principal is not in
  the roster does not start; the Agents editor says so.
- **Conversations are shared** by everyone who sees the agent, and stored (below).

What to keep in mind:

- **The principal's tier is the boundary, and only with authentication on.** With
  authentication off (the default) every caller of the studio is admin, so the agent can use
  every studio tool; the chat says so.
- **Permission cards are the agent's courtesy.** The chat shows each request with the agent's
  own options and never answers one for you, but an agent decides what it asks about.
- **The agent's own tools are the harness's.** Its shell, file and web tools work outside the
  studio, starting in its volume; lock them down in the harness's own configuration, and say
  so in the profile's *own tools*. The profile records your declaration; it does not enforce it.
- **A volume is where the agent starts, not a fence.** With its own tools open, the agent runs
  as your system user and can read and write whatever you can: your home folder,
  `~/.haywire` (the volumes file, this library's profiles file, and, with authentication on,
  `security.json` with every agent principal's token), and the `haywire` command line. So an
  agent with open tools can reach anything in the studio that you can, whatever its
  principal; the same holds for anyone who may edit a Python node. Only the harness's own
  lockdown or sandbox confines it.
- **Anything the agent reads can carry instructions** (graphs, component source, web pages):
  prompt injection is not solved.

<!-- marketstall:share-url:start -->
Always the latest (tracks the current branch):

```sh
https://github.com/going-haywire/haybale-agents/blob/master/marketstall.toml
```

Frozen to this version:

```sh
https://github.com/going-haywire/haybale-agents/blob/v0.0.3/marketstall.toml
```
<!-- marketstall:share-url:end -->

Local library for haybale-agents project

## Nodes
### Agents
- **Ask LLM** — Sends a prompt to an LLM endpoint and gives out the whole answer
- **LLM Chunk Event** — Triggered for each chunk of an answer Stream LLM sends, cut by its Split
- **Stream LLM** — Sends a prompt to an LLM endpoint and gives out the answer in chunks while it arrives

## Types
- **LLM Chunk Callback** — Subscription for the chunks of a streamed LLM answer

## States
- **Chat** — The chats with agents: each agent process, its session and its transcript
- **Chat view** — The chat this session's chat editor shows
- **LLM endpoints** — The LLM endpoints the LLM nodes call: the profiles file's [endpoints] tables

## Editors
- **Agents** — The agents this studio can start, and as whom
- **Chat** — Chat with the agents an admin started; they reach the studio through the Farmhand bridge.
