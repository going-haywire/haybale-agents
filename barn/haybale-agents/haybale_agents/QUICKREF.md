# haybale-agents — component index (v0.0.12)

## node
- `haybale-agents:node:AskLlmNode` — Ask LLM — Sends a prompt to an LLM endpoint and gives out the whole answer  _tags: llm, ai, prompt, model, chat, completion, openai, ollama, text, agent, claude, codex, json, schema, structured, extract_
- `haybale-agents:node:CosineSimilarityNode` — Cosine Similarity — Gives how alike two vectors point, from -1 to 1, such as two texts' embeddings  _tags: cosine, similarity, vector, embedding, embeddings, compare, distance, semantic_
- `haybale-agents:node:EmbedTextNode` — Embed Text — Turns a text into its embedding vector through an LLM server endpoint  _tags: llm, ai, embedding, embeddings, vector, embed, similarity, search, semantic, openai, ollama, text_
- `haybale-agents:node:LlmChunkEventNode` — LLM Chunk Event — Triggered for each chunk of an answer Stream LLM or LLM Conversation sends, cut by its Split  _tags: llm, stream, chunk, sentence, word, event, callback, text_
- `haybale-agents:node:LlmConversationNode` — LLM Conversation — A conversation with an LLM endpoint: each Ask is a turn that remembers the earlier ones  _tags: llm, ai, prompt, model, chat, conversation, history, memory, turn, dialog, agent, claude, codex, openai, ollama_
- `haybale-agents:node:StreamLlmNode` — Stream LLM — Sends a prompt to an LLM endpoint and gives out the answer in chunks while it arrives  _tags: llm, ai, prompt, stream, chunk, sentence, model, openai, ollama_

## type
- `haybale-agents:type:LLM_CHUNK_CALLBACK` — LLM Chunk Callback — Subscription for the chunks of a streamed LLM answer

## widget
- `haybale-agents:widget:TextPeekWidget` — TextPeekWidget — Shows a long read-only text as one line, and the whole text in a dialog

## state
- `haybale-agents:state:ChatState` — Chat — The chats with agents: each agent process, its session and its transcript
- `haybale-agents:state:ChatView` — Chat view — The chat this session's chat editor shows
- `haybale-agents:state:GuideView` — Guide view — The page of the agents guide this session's Guide editor shows
- `haybale-agents:state:LlmState` — LLM endpoints — The LLM endpoints the LLM nodes call, servers and agent programs: the profiles file's [endpoints] tables

## editor
- `haybale-agents:editor:AgentsEditor` — Agents — The agents this studio can start, and as whom
- `haybale-agents:editor:ChatEditor` — Chat — Chat with the agents an admin started; they reach the studio through the Farmhand bridge.
- `haybale-agents:editor:GuideEditor` — Agents guide — How to set this machine up for agents in the studio, step by step.
