# Agents

**Agents** brings AI agents into the Haywire studio. You chat with an agent beside your
graphs, and it works in the studio with you: it reads your graphs, adds and connects nodes,
checks errors and starts a graph. You watch every step it takes in the chat.

Haywire does not contain the agent. It starts an agent **program** that is already on your
machine, such as OpenCode, Claude Code, Codex or goose, and talks to it over the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP). The agent reaches the studio
only through the Farmhand bridge, as an agent principal you create for it.

## What it adds to the studio

- **Agents** (left bar): the agents this studio can start, and as whom. *Add an agent* lists
  the programs Haywire has a recipe for, as found on this machine, and *Other program…*;
  each agent is sandboxed or open. Each agent's row starts and stops it and lists its
  conversations.
- **Chat** (aside): one tab per agent, so several can run side by side. It streams the
  agent's answers, its thinking and every tool call, and shows its permission requests as
  cards. An admin picks the model.
- **Conversations**, stored from the first prompt and kept across projects and studio runs:
  continue, rename, copy as Markdown or delete them.
- **Agents guide**: how to set this machine up, step by step. It opens from the Agents
  editor.
- **LLM endpoints and nodes**: *Ask LLM*, *Stream LLM*, *LLM Conversation* and *LLM Chunk Event* call any
  OpenAI-compatible endpoint from a graph, a hosted API or a local server such as Ollama.
  The endpoints are set in the Agents editor. An endpoint can also be an *agent program*,
  so a Claude Code or Codex subscription serves a graph: it starts sandboxed, with no MCP
  servers and none of your own settings for it, and cannot reach the studio.
  *LLM Conversation* remembers: each *Ask* is a turn that the model answers knowing the
  earlier ones, while the studio runs.
- **Embeddings**: *Embed Text* turns a text into its embedding vector through a server
  endpoint whose model is an embedding model (Ollama's `nomic-embed-text`, OpenAI's
  `text-embedding-3-small`, …), and *Cosine Similarity* compares two vectors, to search,
  sort or group texts by meaning. Agent programs give no embeddings.

## What an agent may do

An agent has two kinds of rights:

1. **In the studio**, its principal's tier (`view`, `operate`, `edit`, `admin`) caps what
   it may do, as for a person. With authentication off (the default), every caller is admin,
   the agent included.
2. **On your machine**, the program has its own tools: a shell, files, the web. A
   *sandboxed* agent starts with Haywire's recipe, which turns them off (OpenCode, Claude
   Code, Codex, goose). An *open* agent keeps them, as its settings and those of the folder
   it starts in allow; it needs a principal with `admin`.

Before you rely on an agent, read
[What stays unsafe](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/80-what-stays-unsafe.md).

## Get started

You need a program installed and signed in on the studio's machine. Read the guide first: in
the studio, the **Agents** editor (left bar) → the guide button. On GitHub:

1. [What you get](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/10-what-you-get.md):
   the two kinds of rights an agent has, in the studio and on your machine.
2. [Choose a program](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/20-choose-a-program.md).
3. [Install it and sign in](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/30-install-and-sign-in.md).
4. [Add the agent in the studio](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/40-add-the-agent.md).
5. [Other programs](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/45-other-programs.md):
   the commands of programs Haywire has no recipe for.
6. [Where it starts and what it may do](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/50-where-it-starts.md):
   sandboxed or open.
7. [Chatting](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/60-chatting.md).
8. [When something goes wrong](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/70-when-something-goes-wrong.md).
9. [What stays unsafe](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/80-what-stays-unsafe.md).
10. [Reference](https://github.com/going-haywire/haybale-agents/blob/master/barn/haybale-agents/haybale_agents/guide/90-reference.md):
   the profiles file, what the agent gets, what *Add an agent* runs.

<!-- marketstall:share-url:start -->
Always the latest (tracks the current branch):

```sh
https://github.com/going-haywire/haybale-agents/blob/master/marketstall.toml
```

Frozen to this version:

```sh
https://github.com/going-haywire/haybale-agents/blob/v0.0.12/marketstall.toml
```
<!-- marketstall:share-url:end -->

Chat with AI agents that work in the studio, and LLM nodes for your graphs

## Nodes
### Agents
- **Ask LLM** — Sends a prompt to an LLM endpoint and gives out the whole answer
- **Cosine Similarity** — Gives how alike two vectors point, from -1 to 1, such as two texts' embeddings
- **Embed Text** — Turns a text into its embedding vector through an LLM server endpoint
- **LLM Chunk Event** — Triggered for each chunk of an answer Stream LLM or LLM Conversation sends, cut by its Split
- **LLM Conversation** — A conversation with an LLM endpoint: each Ask is a turn that remembers the earlier ones
- **Stream LLM** — Sends a prompt to an LLM endpoint and gives out the answer in chunks while it arrives

## Types
- **LLM Chunk Callback** — Subscription for the chunks of a streamed LLM answer

## Widgets
- **TextPeekWidget** — Shows a long read-only text as one line, and the whole text in a dialog

## States
- **Chat** — The chats with agents: each agent process, its session and its transcript
- **Chat view** — The chat this session's chat editor shows
- **Guide view** — The page of the agents guide this session's Guide editor shows
- **LLM endpoints** — The LLM endpoints the LLM nodes call, servers and agent programs: the profiles file's [endpoints] tables

## Editors
- **Agents** — The agents this studio can start, and as whom
- **Agents guide** — How to set this machine up for agents in the studio, step by step.
- **Chat** — Chat with the agents an admin started; they reach the studio through the Farmhand bridge.
