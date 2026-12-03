# Choose a harness

Pick the harness that fits what you already have. You can add several and try them side by
side; each gets its own tab in the chat.

| You have | Take | Its model runs |
|---|---|---|
| Nothing yet, and want to try it for free | **OpenCode** | OpenCode's hosted models (free, with a usage limit), or any provider you sign in to |
| A Claude subscription or an Anthropic API key | **Claude Code** | Anthropic's servers |
| A ChatGPT plan or an OpenAI API key | **Codex** | OpenAI's servers |
| A model on your own machine (Ollama, LM Studio) | **goose** or **OpenCode** | your machine |

Haywire has a **recipe** for these four harnesses: it knows their command and can sandbox
them, turning their own shell, file and web tools off so that the agent reaches only the
studio ([Where it starts and what it may do](50-where-it-starts.md)). Other harnesses work
too, as *Other program…*, but they are always open: their own tools stay as their own
settings leave them ([Other programs](45-other-programs.md)).

## Claude Code and a claude.ai subscription

Anthropic's terms restrict signing in with a claude.ai subscription in third-party apps. An
API key (`ANTHROPIC_API_KEY`) is the documented path. The choice is yours.

Next: [Install it and sign in](30-install-and-sign-in.md).
