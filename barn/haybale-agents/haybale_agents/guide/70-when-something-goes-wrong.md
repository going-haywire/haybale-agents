# When something goes wrong

The chat and the Agents editor say what failed. The program's own messages go to
`~/.haywire/db/haybale_agents/logs/<name>.log`; the chat shows its last lines when the agent
fails.

| What you see | Why | What to do |
|---|---|---|
| *Add an agent* shows *not installed* | The program is not on the studio's `PATH` | [Install it](30-install-and-sign-in.md), then start the studio from an environment whose `PATH` has it |
| *Add an agent* shows *not run* | A mise shim whose tool is not active, or a launcher that installs on first run | Activate the tool, or install the program directly |
| *needs its ACP adapter* | Claude Code and Codex speak ACP through an adapter | Install it: [Claude Code](30-install-and-sign-in.md#claude-code), [Codex](30-install-and-sign-in.md#codex) |
| *The principal … is not in the roster* | The profile names a principal that does not exist | [Create it](40-add-the-agent.md#create-its-principal) |
| *wants you to sign in first* | The program has no login | Sign in in a terminal ([Install it and sign in](30-install-and-sign-in.md)) |
| *Not set in the studio's environment, so not passed* | The profile names a variable the studio does not have | Set it where you start the studio, then restart the studio |
| *The Farmhand bridge does not start* | No project is open, or the project's environment is broken | Open a project; run `uv sync` in it |
| *Haywire checked its recipe with …, not with this version*, or *the recipe is applied but not checked with …* | The program's version is not one its recipe was checked with | Ask the sandboxed agent what tools it has; [Sandboxed](50-where-it-starts.md#sandboxed) |
| *This command started …, not …* | A sandboxed agent's `path` (or a hand-edited file) starts another program than its recipe's | Point `path` at the program's executable, or make the agent Open |
| *… did not take a title for the conversation* | An older or newer codex-acp without `session/set_title` | Update codex-acp, or make the agent Open |
| *… is in the old format of profiles.toml* | The profiles file was written by an earlier version | Change it as the message says ([Reference](90-reference.md#the-profiles-file)) |
| The agent says it cannot read or write a file | It is sandboxed | [A sandboxed agent cannot read or write files](50-where-it-starts.md#sandboxed) |
| The agent says it has none of the studio's tools, or only `farmhand_studio_status` and `farmhand_studio_connect` | The program read the studio's tools before the bridge reached the studio (at the start, or after the studio restarted), and does not read them again ([haywire#328](https://github.com/going-haywire/haywire/issues/328)) | Claude Code: send `/mcp reconnect farmhand`. Others: stop the agent and start it again |
| A local model ignores the studio's tools, or answers nonsense | Its context window cannot hold the program's prompt: Ollama serves a model with 4,096 tokens unless told otherwise, and OpenCode's prompt alone is about 13,000. Ollama cuts what does not fit | Give the model a larger context, such as 32,768 tokens: `OLLAMA_CONTEXT_LENGTH=32768` for the Ollama service, or a model made with `PARAMETER num_ctx 32768`. Or try a larger or hosted model |
| OpenCode does not call a studio tool it should know | OpenCode runs the studio's tools through Code Mode: the model looks a tool up with `search` and calls it in JavaScript, which small models often fail at | Ask it to search for the tool first, or use a larger model |
| *Free usage limit reached* (OpenCode) | OpenCode's free hosted models have a limit | Sign in to a provider (`opencode auth login`) |
