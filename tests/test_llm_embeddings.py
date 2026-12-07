"""Embed Text and Cosine Similarity, and the client's embeddings call, against a fake OpenAI-compatible server."""

from __future__ import annotations

import importlib
import math
import threading
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from llm_support import Reply

from haybale_agents.chat.profiles import profiles_path
from haybale_agents.llm.backend import LlmError, Refused
from haybale_agents.llm.client import HttpEndpointBackend
from haybale_agents.llm.endpoints import LlmEndpoint, save_endpoint
from haybale_agents.nodes.cosine_similarity import cosine_similarity

EMBED = ("haybale_agents.nodes.embed_text", "EmbedTextNode")
COSINE = ("haybale_agents.nodes.cosine_similarity", "CosineSimilarityNode")
EDIT = "Agents editor → LLM endpoints → Fake → Edit → Features"


def _server(fake_openai: Any, *features: tuple[str, bool]) -> LlmEndpoint:
    found = LlmEndpoint("fake", "Fake", fake_openai.base_url, "embed-model", timeout_s=5, features=features)
    save_endpoint(found, profiles_path())
    return found


# --- the client --------------------------------------------------------------------------------


def test_embed_posts_the_text_and_returns_the_vector(fake_openai: Any) -> None:
    fake_openai.vector = [1, 0.5, -2]
    backend = HttpEndpointBackend(
        LlmEndpoint("fake", "Fake", fake_openai.base_url, "embed-model"), environ={}
    )

    assert backend.embed("a text") == [1.0, 0.5, -2.0]
    request = fake_openai.requests[-1]
    assert request["path"] == "/v1/embeddings"
    assert request["body"] == {"model": "embed-model", "input": "a text"}


@pytest.mark.parametrize(
    "vector", [[], "nope", [1, "x"], [True, False]], ids=["empty", "text", "mixed", "bools"]
)
def test_an_answer_without_a_vector_of_numbers_is_an_error(fake_openai: Any, vector: Any) -> None:
    fake_openai.vector = vector
    backend = HttpEndpointBackend(LlmEndpoint("fake", "Fake", fake_openai.base_url, "m"), environ={})

    with pytest.raises(LlmError, match="answered no embedding of numbers"):
        backend.embed("t")


def test_a_refused_embedding_is_a_refusal_with_the_servers_reason(fake_openai: Any) -> None:
    fake_openai.reply = Reply(
        status=400, body={"error": {"message": "this model does not support embeddings"}}
    )
    backend = HttpEndpointBackend(LlmEndpoint("fake", "Fake", fake_openai.base_url, "m"), environ={})

    with pytest.raises(Refused) as raised:
        backend.embed("t")
    assert raised.value.reason == "this model does not support embeddings"


# --- Embed Text ----------------------------------------------------------------------------------


@pytest.fixture
def graph(library_system: Any) -> Any:
    from haywire.api.workbench import BaseGraph
    from haywire.core.graph.scheduler import SyncScheduler

    return BaseGraph(filestem="Embed Test Graph", validation_scheduler=SyncScheduler())


def _node(graph: Any, module: str, name: str) -> Any:
    cls = getattr(importlib.import_module(module), name)
    wrapper = graph.create_node_wrapper(cls.class_identity.registry_key, position=(0, 0))
    assert wrapper is not None and isinstance(wrapper.node, cls)
    return wrapper.node


def _context() -> MagicMock:
    context = MagicMock()
    context.cancel = None
    return context


def _warnings(node: Any) -> list[str]:
    return [w.message for w in node.wrapper.state.warnings if w.kind in ("llm", "llm-features")]


@pytest.mark.integration
def test_embed_text_gives_out_the_vector(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    _server(fake_openai, ("embeddings", True))
    node = _node(graph, *EMBED)
    node.settings.endpoint = "fake"

    node.worker(_context(), text="dogs run in the park")

    assert node.ports["vector"].get_value() == [0.25, -0.5, 1.0]
    assert fake_openai.requests[-1]["body"] == {"model": "embed-model", "input": "dogs run in the park"}
    assert _warnings(node) == []


@pytest.mark.integration
def test_embed_text_keeps_its_vector_and_asks_again_only_for_another_text(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _server(fake_openai)
    node = _node(graph, *EMBED)
    node.settings.endpoint = "fake"
    node.worker(_context(), text="one")
    fake_openai.vector = [9.0]

    node.worker(_context(), text="one")
    assert node.ports["vector"].get_value() == [0.25, -0.5, 1.0]
    assert len(fake_openai.requests) == 1

    node.worker(_context(), text="two")
    assert node.ports["vector"].get_value() == [9.0]


@pytest.mark.integration
def test_an_empty_text_or_no_endpoint_asks_nothing(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    _server(fake_openai)
    node = _node(graph, *EMBED)

    node.worker(_context(), text="no endpoint yet")
    assert node.ports["vector"].get_value() == []
    assert _warnings(node) == [
        "Pick an LLM endpoint in the node's settings, or add it under LLM endpoints in the Agents editor"
    ]
    node.settings.endpoint = "fake"
    node.worker(_context(), text="   ")
    assert node.ports["vector"].get_value() == []
    assert fake_openai.requests == []


@pytest.mark.integration
def test_an_agent_program_is_a_node_error(graph: Any, chat_home: Path) -> None:
    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    node = _node(graph, *EMBED)
    node.settings.endpoint = "sub"

    assert _warnings(node) == [
        "Sub is an agent program, and an agent program gives no embeddings: pick a server endpoint "
        "whose model is an embedding model"
    ]
    with pytest.raises(LlmError, match="Sub is an agent program, and an agent program gives no embeddings"):
        node.worker(_context(), text="t")


@pytest.mark.integration
def test_a_server_without_embeddings_is_a_node_error_before_any_call(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _server(fake_openai, ("embeddings", False))
    node = _node(graph, *EMBED)
    node.settings.endpoint = "fake"

    with pytest.raises(LlmError) as raised:
        node.worker(_context(), text="t")

    message = str(raised.value)
    assert message.startswith("Fake: its model 'embed-model' gives no embeddings.")
    assert f"mark Embeddings Yes in the {EDIT}" in message
    assert _warnings(node) == [message]  # said on the card as soon as it is picked
    assert fake_openai.requests == []


@pytest.mark.integration
def test_a_refusal_of_unknown_support_names_embeddings(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _server(fake_openai)
    fake_openai.reply = Reply(status=400, body={"error": {"message": "model does not support embeddings"}})
    node = _node(graph, *EMBED)
    node.settings.endpoint = "fake"

    with pytest.raises(LlmError) as raised:
        node.worker(_context(), text="t")

    message = str(raised.value)
    assert message.startswith("Embeddings: Fake refused the request (model does not support embeddings).")
    assert f"mark Embeddings No in the {EDIT}" in message


@pytest.mark.integration
def test_a_refusal_with_embeddings_supported_stays_the_servers_error(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _server(fake_openai, ("embeddings", True))
    fake_openai.reply = Reply(status=400, body={"error": {"message": "input too long"}})
    node = _node(graph, *EMBED)
    node.settings.endpoint = "fake"

    with pytest.raises(LlmError, match="HTTP 400.*input too long"):
        node.worker(_context(), text="t")


@pytest.mark.integration
def test_a_stopping_graph_ends_the_call(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    _server(fake_openai)
    fake_openai.reply = Reply(delay_s=30)
    node = _node(graph, *EMBED)
    node.settings.endpoint = "fake"
    context = _context()
    context.cancel = threading.Event()
    context.cancel.set()

    assert node.worker(context, text="t") is None
    assert not hasattr(node.store, "vector")


@pytest.mark.integration
def test_the_picker_lists_only_endpoints_that_may_embed(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    from haybale_agents.llm.embeddings import endpoint_options

    path = profiles_path()
    save_endpoint(
        LlmEndpoint("emb", "Emb", fake_openai.base_url, "e", features=(("embeddings", True),)), path
    )
    save_endpoint(LlmEndpoint("maybe", "Maybe", fake_openai.base_url, "m"), path)
    save_endpoint(
        LlmEndpoint("chat", "Chat", fake_openai.base_url, "c", features=(("embeddings", False),)), path
    )
    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), path)

    assert sorted(endpoint_options()) == ["emb", "maybe"]


# --- Cosine Similarity ------------------------------------------------------------------------------


def test_cosine_similarity_of_alike_unrelated_and_opposite_vectors() -> None:
    assert cosine_similarity([1.0, 2.0], [2.0, 4.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 3.0]) == pytest.approx(0.0)
    assert cosine_similarity([1.0, 1.0], [-1.0, -1.0]) == pytest.approx(-1.0)
    assert cosine_similarity([1.0, 0.0], [1.0, 1.0]) == pytest.approx(1 / math.sqrt(2))


def test_cosine_similarity_of_an_empty_vector_is_zero() -> None:
    assert cosine_similarity([], [1.0]) == 0.0


@pytest.mark.parametrize(
    ("a", "b", "message"),
    [([1.0, 2.0], [1.0], "A has 2 numbers and B 1"), ([0.0, 0.0], [1.0, 1.0], "a vector of zeros")],
    ids=["lengths", "zeros"],
)
def test_cosine_similarity_errors(a: list[float], b: list[float], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        cosine_similarity(a, b)


@pytest.mark.integration
def test_the_cosine_node_gives_out_the_similarity(graph: Any) -> None:
    node = _node(graph, *COSINE)

    node.worker(_context(), a=[1.0, 0.0], b=[1.0, 0.0])

    assert node.ports["similarity"].get_value() == pytest.approx(1.0)
