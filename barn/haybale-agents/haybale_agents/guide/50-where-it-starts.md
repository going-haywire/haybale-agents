# Where it starts and what it may do

**An agent may do on this machine what its starting folder allows its harness to do.** You
choose the folder in the profile's *Starts in*:

| Where it starts | Its own tools (shell, files, web) | Who may see it |
|---|---|---|
| **Its own folder** (the default) | Locked by Haywire's recipe while *Lock its own tools* is on (the default for a harness with a recipe); open when it is off | Locked: anyone whose tier reaches its principal's. Open: at least `edit` |
| **The project, or another volume** | What that folder sets up for its harness, merged with your global settings for it. Haywire adds nothing | At least `edit`: Haywire cannot see what the folder allows |

The studio's own tools are the same everywhere: the bridge, capped by the principal's tier.

## Its own folder

Each agent has a folder of its own, `~/.haywire/db/haybale_agents/volumes/<name>`, made when
it starts (again, if someone removed it). It is a plain folder, not a volume: the Volumes
editor does not show it. To see it there, or to point something else at it, add a volume in
the Volumes editor with the folder as its location. That volume is yours: you rename, move
or delete it like any other, and deleting the agent leaves it alone. The agent keeps
starting in its own folder; to start it in the volume instead, choose the volume in
*Starts in*.

With *Lock its own tools* on, Haywire starts the harness with its recipe. A recipe changes
none of your files and writes nothing into the agent's folder, where the agent could change
it back; it reaches the harness through the agent's process.

| Harness | What the recipe turns off | How |
|---|---|---|
| OpenCode | every built-in tool: shell, files, web, subagents | the permission rules in `OPENCODE_CONFIG_CONTENT`: deny everything, allow the studio's tools and Code Mode, whose web access stays denied |
| Claude Code | every built-in tool: shell, files, web, subagents | the session's options: no built-in tools, those tools named as disallowed, and only the session's MCP servers (`strictMcpConfig`) |
| Codex | its shell and web search; file edits run in a read-only sandbox and ask you first (*sandboxed*) | `CODEX_CONFIG`, with each MCP server of your own Codex settings switched off; the adapter's read-only mode; and a title for each conversation: Codex names an untitled one in a side thread that runs with your own Codex settings, shell included |
| goose | every extension of its own: shell, files, code analysis, subagents, and the extension manager that could switch them back on | a goose configuration of its own in Haywire's storage (`GOOSE_PATH_ROOT`), with your provider and model copied in |

**Only the studio's MCP server.** MCP servers you added to a harness's own settings (a
filesystem server, say) would give the agent their tools back, so a recipe keeps them away
too: the agent gets the Farmhand bridge and nothing else.

**The command has to start that harness.** A recipe means nothing to another program: when
the agent that answers is not the recipe's harness, the start stops and says so. Codex has to
take the conversation's title too; when it does not, the start stops as well.

Harnesses change their settings between releases, so each recipe names the versions it was
checked with. When the agent reports another version, the chat says the recipe is applied
but not checked: ask the agent what it can do before you trust it.

A harness without a recipe can still be marked locked; that is your declaration, and the
row says *tools locked, not enforced*. Lock it in the harness's own settings first.

**A locked agent cannot read or write files**, not even in its own folder. A studio tool for
volumes is planned. Until then, an agent that needs files starts with its own tools open, or
in a folder whose settings allow what it needs.

## The project, or another volume

Started in another volume, the agent runs as the harness would in that folder from a
terminal: with that folder's settings for the harness, if it has any, on top of your global
ones. The profile dialog says whether the folder has settings for the harness:

| Harness | Where it reads a folder's settings |
|---|---|
| OpenCode | `opencode.json`, `opencode.jsonc`, `.opencode/` |
| Claude Code | `.claude/settings.json`, `.claude/settings.local.json` |
| Codex | `.codex/` (only for a folder Codex trusts) |
| goose | none: it runs with your global goose settings |

So a project can give its agents exactly the rights its team set up for that harness. It
also means that a project you cloned decides what an agent started in it may do on your
machine: its settings can open the shell, and some harnesses run code a folder brings with
it (OpenCode plugins, Claude Code hooks). Start agents in a project folder only for projects
you trust.

## Changing it

Edit the profile (**Edit** in the ⋮ menu on its row). A change takes effect when the agent
starts again.

The row says it in short: *tools open*, *tools locked* or *tools sandboxed* in its own
folder, *tools from folder* elsewhere; its tooltip has the long form. The tooltip on the
agent's name says what it runs, as which principal, and where it starts.

Next: [Chatting](60-chatting.md).
