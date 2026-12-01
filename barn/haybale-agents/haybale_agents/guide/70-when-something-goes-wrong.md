# When something goes wrong

The chat and the Agents editor say what failed. The harness's own messages go to
`~/.haywire/db/haybale_agents/logs/<name>.log`; the chat shows its last lines when the agent
fails.

| What you see | Why | What to do |
|---|---|---|
| *Find agents* shows *not installed* | The harness is not on the studio's `PATH` | [Install it](30-install-and-sign-in.md), then start the studio from an environment whose `PATH` has it |
| *Find agents* shows *not run* | A mise shim whose tool is not active, or a launcher that installs on first run | Activate the tool, or install the harness directly |
| *needs its ACP adapter* | Claude Code and Codex speak ACP through an adapter | Install it: [Claude Code](30-install-and-sign-in.md#claude-code), [Codex](30-install-and-sign-in.md#codex) |
| *The principal … is not in the roster* | The profile names a principal that does not exist | [Create it](40-add-the-agent.md#create-its-principal) |
| *wants you to sign in first* | The harness has no login | Sign in in a terminal ([Install it and sign in](30-install-and-sign-in.md)) |
| *Not set in the studio's environment, so not passed* | The profile names a variable the studio does not have | Set it where you start the studio, then restart the studio |
| *The Farmhand bridge does not start* | No project is open, or the project's environment is broken | Open a project; run `uv sync` in it |
| *The recipe is applied but not checked with …* | The harness's version is newer than the recipe | Ask the agent what tools it has; [Where it starts](50-where-it-starts.md) |
| *declared locked, but Haywire has no recipe* | The harness has no recipe | Lock it in its own settings, or turn *Lock its own tools* off |
| The agent says it cannot read or write a file | Its own tools are locked | [A locked agent cannot read or write files](50-where-it-starts.md#its-own-folder) |
| The agent says it has none of the studio's tools | The studio was restarted during the conversation, and the harness read the studio's tools only once | Claude Code: send `/mcp reconnect farmhand`. Others: stop the agent and start it again |
| The agent ignores the studio's tools, or answers nonsense | The model is too small, or its context cannot hold the tools | Try a larger model |
| *Free usage limit reached* (OpenCode) | OpenCode's free hosted models have a limit | Sign in to a provider (`opencode auth login`) |
