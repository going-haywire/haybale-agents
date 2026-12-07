# Embed Text

Turns a text into its embedding vector through an LLM server endpoint

Turns `Text` into its embedding vector, a list of numbers that stands for its meaning.

Texts of similar meaning give vectors that point in a similar direction: compare two
with *Cosine Similarity*, to search, sort or group texts by meaning. The vector's
length is the model's (768 for `nomic-embed-text`, 1536 for `text-embedding-3-small`)
whatever the text's length, and vectors of different models do not compare.

Pick the `Endpoint` in the node's settings: a **server** endpoint made under *LLM
endpoints* in the Agents editor whose model is an **embedding model**, such as Ollama
with `nomic-embed-text` or OpenAI with `text-embedding-3-small`. A chat model does not
embed, so this is usually an endpoint of its own beside the one Ask LLM uses. The
picker lists only the endpoints that may embed.

- An **agent program** gives no embeddings: picking one is an error on the node.
- An endpoint whose *Embeddings* feature is *No* is an error on the node, with where to
  change it. Ollama and LM Studio say which of their models embed; OpenAI and vLLM do
  not, so their feature stays unknown: the node asks, and if the server refuses, the
  error says Embeddings may be why.

An empty `Text` asks nothing and gives an empty `Vector`; so does an endpoint not
picked yet, with a hint on the card. The node asks again only when the text or the
endpoint's server or model changes: the last vector is kept with the graph. A server
that cannot be reached, an error answer and a missing key are errors on the node.

## Inlets

- **Text** · `STRING` — The text to embed

## Outlets

- **Vector** · `ARRAY` — The text's embedding vector; empty for an empty text

## Settings

- **Endpoint** (settings) · default `''` — The LLM endpoint that gives the vector: a server whose model is an embedding model, by its name in the Agents editor; resolved on each machine, so a graph from another machine keeps the name

## Reference

- Ports: `text` (`haywire-core:type:STRING`), `vector` (`haybale-core:type:ARRAY`)
- Settings: `settings.endpoint`
