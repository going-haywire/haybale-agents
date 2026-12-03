# Reference

## The profiles file

The Agents editor writes `~/.haywire/db/haybale_agents/profiles.toml`, a per-user file a
project cannot override. You can also edit it by hand; the editor keeps your comments and
writes nothing while the file has an error.

```toml
[agents.opencode]
label = "OpenCode"
command = ["opencode", "acp"]   # the first item is looked up on PATH
principal = "chat-opencode"     # a roster agent principal
env = []                        # names of variables to pass from the studio's environment
# volume = "haywire-core:volume:project"   # left out: its own folder
own_tools = "locked"            # open / locked / sandboxed
recipe = "opencode"             # Haywire's lock: opencode, claude, codex or goose
local_only = true               # only sessions on the studio's machine may write
model_runs = "provider"         # local (this machine) / provider (a provider's servers)
model_by = "OpenCode Zen"       # who runs it, in words
model = "opencode/big-pickle"   # the model chosen in the chat (written by the chat)
```

- **`own_tools` and `recipe`.** In its own folder, `own_tools = "locked"` or `"sandboxed"`
  with a `recipe` turns the harness's own tools off; without a recipe it is your
  declaration. In a volume the folder decides, and the agent counts as open.
- **`volume`** left out: the agent's own folder, `~/.haywire/db/haybale_agents/volumes/<name>`.
  A profile that names `haybale-agents:volume:<name>`, as earlier versions did for that
  folder, also starts there.
- **`env`** cannot name a variable the profile's recipe sets itself.
- An older haybale-agents does not know `recipe` or `model` and refuses the whole file,
  rather than start an agent unlocked.

The same file holds the LLM endpoints that nodes use, `[endpoints.<name>]`.

## What the agent gets

- **Its environment:** `HOME`, `PATH`, `USER`, `LOGNAME`, `SHELL`, `TERM`, the variables the
  profile names, `FARMHAND_PRINCIPAL`, and those its recipe sets.
- **Its MCP servers:** the Farmhand bridge, and nothing else. With its own tools locked,
  not those of your own harness settings either. Open, more servers go into the harness's
  own settings.
- **Its log:** its stderr goes to `~/.haywire/db/haybale_agents/logs/<name>.log`.
- **Recipe files:** goose's locked configuration lives in
  `~/.haywire/db/haybale_agents/recipes/<name>/`.

## What *Find agents* runs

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

It installs nothing: it never runs `npx` or `uvx`, nor a mise shim whose tool is not
active, nor anything that resolves to aqua or pkgx. Every command runs with mise offline,
in an empty folder, with the environment the agent would get, with 15 s each, four
harnesses at a time. It reads no credential file and keeps of a status answer only whether
and how the harness is signed in. Where the model runs comes from that answer and one named
key of the harness's own config: OpenCode's `model` (and that provider's `baseURL`),
goose's `GOOSE_PROVIDER`, Codex's `model_provider`.
