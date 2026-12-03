# Other programs

Haywire talks to any program that speaks ACP, not only to the four it has a recipe for. A
program without a recipe is added as **Other program…** at the end of the list in *Add an
agent*: give the command that starts it in ACP mode.

| Program | Command |
|---|---|
| Gemini CLI | `gemini --acp` |
| Cline | `cline --acp` |
| fast-agent | `fast-agent-acp` |
| GitHub Copilot CLI | `copilot --acp` |
| Kimi Code | `kimi acp` |
| Qwen Code | `qwen --acp` |
| Cursor | `cursor-agent acp` |

Install the program and sign in to it in a terminal first, as for the others
([Install it and sign in](30-install-and-sign-in.md)); its own documentation says how.

## Open, and your responsibility

**Haywire does not restrict these programs.** Another program is always **Open**: it keeps
its own shell, file and web tools, and what it may do on your machine is what its own
settings allow. Setting that up is your responsibility, in the program's own settings,
before you add it. Haywire cannot check that it is set up, so, like every Open agent, it
needs a principal with `admin`, and only users with `admin` see it.

In the studio it is capped like any other agent, by its principal's tier
([Add the agent](40-add-the-agent.md#create-its-principal)).

Next: [Where it starts and what it may do](50-where-it-starts.md).
