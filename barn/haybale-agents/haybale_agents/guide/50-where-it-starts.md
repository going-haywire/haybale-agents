# Where it starts and what it may do

**An agent is Sandboxed or Open.** Each is the safest Haywire can enforce for that program:

| | **Sandboxed** (the default) | **Open** |
|---|---|---|
| OpenCode, Claude Code, goose | Only the studio's tools, through the Farmhand bridge | Its own tools too (shell, files, web), as its settings allow |
| Codex | Its shell and web search are off, file edits run read-only and ask you first, and the bridge is its only MCP server | Its own tools, as its settings allow |
| Another program | — | Always: Haywire does not restrict it ([Other programs](45-other-programs.md)) |
| Starts in | Its own folder | Its own folder, or a volume (the project included) |
| Its principal | Any tier | `admin` |
| Who sees it | Users whose tier reaches its principal's | Users with `admin` |

The studio's own tools are the same everywhere: the bridge, capped by the principal's tier.

## Its own folder

Each agent has a folder of its own, `~/.haywire/db/haybale_agents/volumes/<name>`, made when
it starts (again, if someone removed it). A sandboxed agent always starts there. It is a
plain folder, not a volume: the Volumes editor does not show it. To see it there, or to
point something else at it, choose **Make its folder a volume** in the agent's menu (⋮ on its
row). The Volumes editor comes to the front with its *Add a volume* dialog filled in (the
name `agent-<name>`, a label and the folder as its location); change what you like, then
press *Add*, or *Cancel*. You can also add the volume by hand in the Volumes editor, with the
folder as its location. Once a volume points at the folder, the menu says *Its folder is the
volume …* instead. That volume is yours: you rename, move or delete it like any other, and
deleting the agent leaves it alone. The agent keeps starting in its own folder; to start an
Open agent in the volume instead, choose the volume in *Starts in*.

## Sandboxed

A sandboxed agent starts with Haywire's **recipe** for its program. A recipe changes none of
your files and writes nothing into the agent's folder, where the agent could change it back;
it reaches the program through the agent's process.

| Program | What the recipe turns off | How |
|---|---|---|
| OpenCode | every built-in tool: shell, files, web, subagents | the permission rules in `OPENCODE_CONFIG_CONTENT`: deny everything, allow the studio's tools and Code Mode, whose web access stays denied |
| Claude Code | every built-in tool: shell, files, web, subagents | the session's options: no built-in tools, those tools named as disallowed, and only the session's MCP servers (`strictMcpConfig`) |
| Codex | its shell and web search; file edits run in a read-only sandbox and ask you first | `CODEX_CONFIG`, with each MCP server of your own Codex settings switched off; the adapter's read-only mode; and a title for each conversation: Codex names an untitled one in a side thread that runs with your own Codex settings, shell included |
| goose | every extension of its own: shell, files, code analysis, subagents, and the extension manager that could switch them back on | a goose configuration of its own in Haywire's storage (`GOOSE_PATH_ROOT`), with your provider and model copied in |

**Only the studio's MCP server.** MCP servers you added to a program's own settings (a
filesystem server, say) would give the agent their tools back, so a recipe keeps them away
too: the agent gets the Farmhand bridge and nothing else.

**The command has to start that program.** Haywire knows each program's command, so the
command and the recipe agree. When the agent that answers is still not the recipe's program
(a hand-edited file, or a `path` that starts something else), the start stops and says so.
Codex has to take the conversation's title too; when it does not, the start stops as well.

Programs change their settings between releases, so each recipe names the versions it was
checked with. *Add an agent* says when the installed version is not one of them, and so does
the chat when the agent reports another version: the recipe is applied but not checked. Ask
the agent what it can do before you trust it.

**A sandboxed agent cannot read or write files**, not even in its own folder. A studio tool
for volumes is planned. Until then, an agent that needs files is Open, in its own folder or
in a folder whose settings allow what it needs.

## Open

An open agent keeps its own tools, as its settings allow: your global settings for the
program, and, started in a volume, that folder's settings for it on top, as when you start
it in that folder from a terminal. Haywire adds nothing. A shell holds the authority of the
machine, so an open agent needs a principal with `admin`: the dialog adds it only with one,
and an open agent whose principal has less does not start. Where each program reads a
folder's settings:

| Program | Where it reads a folder's settings |
|---|---|
| OpenCode | `opencode.json`, `opencode.jsonc`, `.opencode/` |
| Claude Code | `.claude/settings.json`, `.claude/settings.local.json` |
| Codex | `.codex/` (only for a folder Codex trusts) |
| goose | none: it runs with your global goose settings |

So a project can give its agents exactly the rights its team set up for that program. It
also means that a project you cloned decides what an agent started in it may do on your
machine: its settings can open the shell, and some programs run code a folder brings with
it (OpenCode plugins, Claude Code hooks). Start agents in a project folder only for projects
you trust.

## Changing it

Edit the profile (**Edit** in the ⋮ menu on its row). A change takes effect when the agent
starts again.

The row says it in short: *sandboxed*, *open*, or *open · from folder* for an open agent
that starts in a volume; its tooltip has the long form. The tooltip on the agent's name
says what it runs, as which principal, and where it starts.

Next: [Chatting](60-chatting.md).
