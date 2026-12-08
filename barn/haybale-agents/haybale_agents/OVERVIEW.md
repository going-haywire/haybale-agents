# Agents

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
