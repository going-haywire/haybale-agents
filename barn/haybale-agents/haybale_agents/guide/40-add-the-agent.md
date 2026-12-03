# Add the agent in the studio

Adding an agent is an admin's job, in the **Agents** editor (the robot in the left bar).

## Create its principal

The agent acts in the studio as an agent principal. Create one in **Accounts** (the account
menu), kind *agent*, with the tier the agent should have, or in a terminal:

```sh
haywire user add chat-opencode --agent --tier edit
```

Start with the lowest tier that does the job: `view` to look, `operate` to start and stop
graphs, `edit` to change them. While authentication is off (the default), every caller of
the studio is admin, the agent included, and the principal is only checked once it is on.

## Pick the program

1. In the Agents editor, press **+** (*Add an agent*). It opens on the programs Haywire has
   a recipe for, OpenCode, Claude Code, Codex and goose, and looks for each on this machine
   as it opens: whether it is installed, its version, whether it is signed in, and whether
   Haywire checked its recipe with that version. The list says which commands it runs for
   that; it installs nothing and changes nothing. **Check again** runs them again, after
   you installed or signed in to something.
2. Pick the program. One that is not installed links to its install section in this guide.
   **Other program…**, at the end, takes a command of your own
   ([Other programs](45-other-programs.md)).

## Its settings

Picking a program opens its settings:

- **Sandboxed** or **Open** (the default is Sandboxed). Sandboxed, the agent reaches only
  the studio; Open, it keeps its own shell, file and web tools too
  ([Where it starts and what it may do](50-where-it-starts.md)). *Other program…* is always
  Open.
- **Starts in**, only under Open: its own folder, or a volume such as the project.
- **Studio tools access level (principal)**: the principal you created; its tier is what
  the agent may do in the studio. A new agent proposes one named `chat-<name>`. An Open
  agent needs a principal with `admin`: until one is chosen, the dialog does not add it.
- **Who may chat with it**: users on the studio's machine only (the default), or everyone
  who sees it.

*Label and environment*, folded below them, holds the name shown in the chat and the
environment variables the agent gets from the studio's environment (a program's sign-in
keys the studio has are filled in). Press **Add**.

To change an agent later, choose **Edit** in the ⋮ menu on its row: the dialog opens
straight on its settings. **Delete**, in the same menu, asks before it deletes the agent.

## Start it

Press **Start** (▶) on its row. The chat opens in the aside, on a new conversation, and says
whether the agent is sandboxed or open. The agent is ready when the chat says so; type your
first message.

Next: [Other programs](45-other-programs.md), or straight on to
[Where it starts and what it may do](50-where-it-starts.md).
