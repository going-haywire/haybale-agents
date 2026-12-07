"""Embed Text — a text in, its embedding vector out, from a server endpoint whose model embeds."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from haybale_core.types import ARRAY
from haywire.api import (
    FLOAT,
    STRING,
    BaseNode,
    ExecutionContext,
    MenuWidget,
    NodeSettings,
    NodeType,
    NodeWarning,
    Promotable,
    TextWidget,
    bag,
    node,
    setting,
)

from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm import embeddings
from haybale_agents.llm.backend import Cancelled, LlmError, Refused, open_backend
from haybale_agents.llm.client import HttpEndpointBackend
from haybale_agents.llm.endpoints import load_endpoints
from haybale_agents.llm.node_support import FEATURES_KIND, endpoint_name


class EmbedTextSettings(NodeSettings):
    """Which endpoint gives the vector."""

    endpoint = setting[STRING](
        "",
        label="Endpoint",
        description=(
            "The LLM endpoint that gives the vector: a server whose model is an embedding model, by "
            "its name in the Agents editor; resolved on each machine, so a graph from another machine "
            "keeps the name"
        ),
        widget=MenuWidget.config(
            properties={"options": embeddings.endpoint_options, "new_value_mode": "add-unique"}
        ),
        promotable=Promotable.CONFIG,
    )


@node(
    label="Embed Text",
    description="Turns a text into its embedding vector through an LLM server endpoint",
    menu="agents",
    search_tags=[
        "llm",
        "ai",
        "embedding",
        "embeddings",
        "vector",
        "embed",
        "similarity",
        "search",
        "semantic",
        "openai",
        "ollama",
        "text",
    ],
    node_type=NodeType.DATA,
)
class EmbedTextNode(BaseNode):
    """Turns `Text` into its embedding vector, a list of numbers that stands for its meaning.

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
    """

    settings = bag(EmbedTextSettings)

    def init(self) -> None:
        self.add(
            STRING.as_inlet(
                "text",
                label="Text",
                widget=TextWidget.config(),
                description="The text to embed",
            )
        )
        self.add(
            ARRAY[FLOAT].as_outlet(
                "vector",
                label="Vector",
                description="The text's embedding vector; empty for an empty text",
            )
        )

    def post_init(self) -> None:
        self.settings._subscribe(self._on_settings_changed)
        self._check_endpoint()

    def _on_settings_changed(self, name: str, value: Any, old: Any) -> None:
        if name == "endpoint":
            self._check_endpoint()
        self.run_again()

    def _check_endpoint(self) -> None:
        """Warn on the card, before any run, when the picked endpoint gives no embeddings."""
        name = str(self.settings.endpoint or "").strip()
        reason = None
        if name:
            try:
                found = next((e for e in load_endpoints() if e.name == name), None)
            except ProfileError:
                found = None
            reason = embeddings.why_not(found) if found is not None else None
        warnings = [NodeWarning(reason, source_version=None, kind=FEATURES_KIND)] if reason else []
        self.wrapper.replace_warnings(FEATURES_KIND, warnings)

    def worker(self, context: ExecutionContext, text: str = "") -> None:
        text = text or ""
        if not text.strip():
            self.out("vector", [])
            return None
        name = endpoint_name(self)
        if name is None:
            self.out("vector", [])
            return None
        backend = open_backend(name)
        endpoint = backend.endpoint
        embeddings.check(endpoint)
        assert isinstance(backend, HttpEndpointBackend)  # an agent program failed the check
        key = _vector_key(name, backend.identity, text)
        if getattr(self.store, "vector_key", None) == key:
            self.out("vector", list(getattr(self.store, "vector", []) or []))
            return None
        try:
            vector = backend.embed(text, cancel=getattr(context, "cancel", None))
        except Cancelled:
            return None
        except Refused as exc:
            named = embeddings.refusal_text(endpoint, exc.reason)
            if named is None:
                raise
            raise LlmError(named) from exc
        self.store.vector_key = key
        self.store.vector = vector
        self.out("vector", vector)
        return None


def _vector_key(name: str, identity: tuple[str, ...], text: str) -> str:
    """Return what decides a vector, hashed: the same key gives the kept vector."""
    return hashlib.sha256(json.dumps([name, list(identity), text]).encode("utf-8")).hexdigest()
