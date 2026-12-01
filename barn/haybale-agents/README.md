# Haybale Agents

## Chat with agents

The **Chat** tab in the studio's aside talks to agent harnesses over the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP v1): OpenCode, Claude Code,
Codex, goose, or any other ACP agent. An agent reaches the studio only through the Farmhand
bridge, as the agent principal its profile names. Several agents can run at once, one tab
each, to try them side by side.

**Read the guide first.** In the studio: the **Agents** editor (left bar) → the guide
button; it opens beside the editor. On GitHub:

1. [What you get](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/10-what-you-get.md):
   the two kinds of rights an agent has, in the studio and on your machine.
2. [Choose a harness](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/20-choose-a-harness.md).
3. [Install it and sign in](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/30-install-and-sign-in.md).
4. [Add the agent in the studio](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/40-add-the-agent.md).
5. [Where it starts and what it may do](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/50-where-it-starts.md):
   its own folder with its own tools locked by Haywire's recipe, or a folder whose own
   settings decide.
6. [Chatting](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/60-chatting.md).
7. [When something goes wrong](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/70-when-something-goes-wrong.md).
8. [What stays unsafe](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/80-what-stays-unsafe.md).
9. [Reference](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/90-reference.md):
   the profiles file, what the agent gets, what *Find agents* runs.

**In short:** an agent counts as its principal's tier in the studio. On your machine it may do
what its starting folder allows its harness: in its own folder Haywire's recipe turns the
harness's own shell, file and web tools off (OpenCode, Claude Code, Codex, goose); in a
project folder, the project's settings for the harness decide, and the agent counts as at
least `edit`. With authentication off (the default) every caller is admin, the agent
included.

## LLM endpoints and nodes

The Agents editor also holds **LLM endpoints**: an OpenAI-compatible base URL, a model and
the name of the variable that holds its key. The *Ask LLM*, *Stream LLM* and *LLM Chunk
Event* nodes name an endpoint; see each node's page below.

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
- **Guide view** — The page of the agents guide this session's Guide editor shows
- **LLM endpoints** — The LLM endpoints the LLM nodes call: the profiles file's [endpoints] tables

## Editors
- **Agents** — The agents this studio can start, and as whom
- **Agents guide** — How to set this machine up for agents in the studio, step by step.
- **Chat** — Chat with the agents an admin started; they reach the studio through the Farmhand bridge.
