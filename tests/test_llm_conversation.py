"""LLM Conversation, placed in a graph, against a fake OpenAI-compatible server and the scripted agent."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest
from chat_support import scripted_profile  # noqa: F401  (loads the scripted recipe)
from haybale_image.value import ImageValue

from haybale_agents.chat.profiles import profiles_path
from haybale_agents.llm.agent_backend import TRANSCRIPT_INTRO
from haybale_agents.llm.endpoints import LlmEndpoint, save_endpoint

pytestmark = pytest.mark.integration

CONVERSATION = ("haybale_agents.nodes.llm_conversation", "LlmConversationNode")
EVENT = ("haybale_agents.nodes.llm_chunk_event", "LlmChunkEventNode")


@pytest.fixture
def graph(library_system: Any) -> Any:
    from haywire.api.workbench import BaseGraph
    from haywire.core.graph.scheduler import SyncScheduler

    return BaseGraph(filestem="LLM Conversation Test Graph", validation_scheduler=SyncScheduler())


@pytest.fixture
def endpoint(chat_home: Path, fake_openai: Any) -> LlmEndpoint:
    found = LlmEndpoint(
        "fake", "Fake", fake_openai.base_url, "fake-model", timeout_s=5, features=(("image_input", True),)
    )
    save_endpoint(found, profiles_path())
    return found


@pytest.fixture
def conversation(graph: Any, endpoint: LlmEndpoint) -> Any:
    node = _node(graph, *CONVERSATION)
    node.settings.endpoint = "fake"
    return node


@pytest.fixture
def agent(graph: Any, chat_home: Path) -> Any:
    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    node = _node(graph, *CONVERSATION)
    node.settings.endpoint = "sub"
    yield node
    node.on_teardown()


def _node(graph: Any, module: str, name: str) -> Any:
    cls = getattr(importlib.import_module(module), name)
    wrapper = graph.create_node_wrapper(cls.class_identity.registry_key, position=(0, 0))
    assert wrapper is not None and isinstance(wrapper.node, cls)
    return wrapper.node


def _context(pin: str = "ask") -> MagicMock:
    context = MagicMock()
    context.control_pin = pin
    context.cancel = None
    return context


def _ask(node: Any, prompt: str, **inputs: Any) -> str | None:
    return node.worker(_context(), prompt=prompt, **inputs)


def _messages(fake_openai: Any) -> list[tuple[str, Any]]:
    return [(m["role"], m["content"]) for m in fake_openai.requests[-1]["body"]["messages"]]


def _warnings(node: Any) -> list[str]:
    return [w.message for w in node.wrapper.state.warnings if w.kind in ("llm", "llm-features")]


# --- A server -----------------------------------------------------------------------------------


def test_each_ask_is_a_turn_that_carries_the_earlier_ones(conversation: Any, fake_openai: Any) -> None:
    fake_openai.reply = ["Hi there."]
    conversation.settings.system = "Be brief"

    assert _ask(conversation, "Hello") == "done"
    fake_openai.reply = ["Fine."]
    assert _ask(conversation, "How are you?") == "done"

    assert _messages(fake_openai) == [
        ("system", "Be brief"),
        ("user", "Hello"),
        ("assistant", "Hi there."),
        ("user", "How are you?"),
    ]
    assert conversation.ports["text"].get_value() == "Fine."
    assert conversation.ports["history"].get_value() == [
        {"role": "user", "text": "Hello"},
        {"role": "assistant", "text": "Hi there."},
        {"role": "user", "text": "How are you?"},
        {"role": "assistant", "text": "Fine."},
    ]
    assert conversation.settings.turns == 2


def test_the_same_prompt_twice_is_two_turns(conversation: Any, fake_openai: Any) -> None:
    _ask(conversation, "Again")
    _ask(conversation, "Again")

    assert len(fake_openai.requests) == 2
    assert conversation.settings.turns == 2


def test_every_turn_goes_with_each_ask_until_reset(conversation: Any, fake_openai: Any) -> None:
    for prompt in ("one", "two", "three"):
        _ask(conversation, prompt)

    assert [m for m in _messages(fake_openai) if m[0] == "user"] == [
        ("user", "one"),
        ("user", "two"),
        ("user", "three"),
    ]
    assert conversation.settings.turns == 3


def test_state_says_what_the_conversation_does(conversation: Any, fake_openai: Any) -> None:
    from llm_support import Reply

    from haybale_agents.llm.backend import LlmError

    seen: list[str] = []
    conversation.settings._subscribe(
        lambda name, value, old: seen.append(value) if name == "state" else None
    )
    assert conversation.settings.state == "new"

    _ask(conversation, "one")
    assert seen == ["asking", "ready"]

    fake_openai.reply = Reply(status=500, body={"error": {"message": "boom"}})
    with pytest.raises(LlmError):
        _ask(conversation, "two")
    assert conversation.settings.state == "failed"
    assert conversation.settings.turns == 1  # the failed turn is not kept

    conversation.worker(_context("reset"))
    assert conversation.settings.state == "new"


def test_a_missing_endpoint_is_a_failed_ask(conversation: Any) -> None:
    from haybale_agents.llm.backend import LlmError

    conversation.settings.endpoint = "nowhere"
    with pytest.raises(LlmError):
        _ask(conversation, "one")
    assert conversation.settings.state == "failed"


def test_state_and_turns_reach_the_graph_on_outlets(conversation: Any, fake_openai: Any) -> None:
    from haywire.core.types.enums import PortType

    ports = {}
    for name in ("state", "turns"):
        conversation.settings._promote(name, PortType.OUTLET)
        ports[name] = conversation.ports[type(conversation.settings).__dict__[name].storage_key]
        assert ports[name].is_outlet()

    _ask(conversation, "one")

    assert ports["state"].get_value() == "ready"
    assert ports["turns"].get_value() == 1


def test_reset_ends_the_conversation(conversation: Any, fake_openai: Any) -> None:
    _ask(conversation, "one")

    assert conversation.worker(_context("reset"), prompt="ignored") is None
    assert conversation.ports["history"].get_value() == []
    assert conversation.settings.turns == 0
    assert len(fake_openai.requests) == 1

    _ask(conversation, "two")
    assert _messages(fake_openai) == [("user", "two")]


@pytest.mark.parametrize(("name", "value"), [("system", "Other"), ("endpoint", "fake2")])
def test_another_endpoint_or_system_ends_the_conversation(
    conversation: Any, fake_openai: Any, name: str, value: str
) -> None:
    save_endpoint(
        LlmEndpoint("fake2", "Fake 2", fake_openai.base_url, "fake-model", timeout_s=5), profiles_path()
    )
    _ask(conversation, "one")

    setattr(conversation.settings, name, value)
    assert conversation.settings.turns == 0

    _ask(conversation, "two")
    assert [m for m in _messages(fake_openai) if m[0] != "system"] == [("user", "two")]


def test_another_model_of_the_endpoint_ends_the_conversation(
    conversation: Any, fake_openai: Any, endpoint: LlmEndpoint
) -> None:
    _ask(conversation, "one")
    save_endpoint(
        LlmEndpoint("fake", "Fake", fake_openai.base_url, "other-model", timeout_s=5), profiles_path()
    )

    _ask(conversation, "two")

    assert _messages(fake_openai) == [("user", "two")]


def test_an_earlier_picture_is_not_sent_again(conversation: Any, fake_openai: Any) -> None:
    conversation.settings.use_image = True
    picture = ImageValue.from_array(np.full((16, 16, 3), 200, dtype=np.uint8))

    _ask(conversation, "What is it?", image=picture)
    _ask(conversation, "And now?", image=picture)

    messages = _messages(fake_openai)
    assert messages[0] == ("user", "What is it?\n[image]")
    assert [part["type"] for part in messages[-1][1]] == ["text", "image_url"]
    assert conversation.ports["history"].get_value()[0] == {"role": "user", "text": "What is it?\n[image]"}


def test_a_failed_turn_is_not_kept(conversation: Any, fake_openai: Any) -> None:
    from llm_support import Reply

    from haybale_agents.llm.backend import LlmError

    _ask(conversation, "one")
    fake_openai.reply = Reply(status=500, body={"error": {"message": "boom"}})

    with pytest.raises(LlmError):
        _ask(conversation, "two")
    assert conversation.settings.turns == 1


def test_no_prompt_or_no_endpoint_warns_and_asks_nothing(
    graph: Any, conversation: Any, fake_openai: Any
) -> None:
    assert _ask(conversation, "  ") is None
    assert _warnings(conversation) == ["No prompt: connect or type one"]

    bare = _node(graph, *CONVERSATION)
    assert _ask(bare, "Hi") is None
    assert fake_openai.requests == []


def test_chunks_go_to_each_listener(graph: Any, conversation: Any, fake_openai: Any) -> None:
    event = _node(graph, *EVENT)
    edge = graph.create_edge_wrapper(event.node_id, "listen_callback", conversation.node_id, "chunks")
    assert edge is not None and edge.state.is_valid()
    fake_openai.reply = ["One. Tw", "o."]
    context = _context()

    conversation.worker(context, prompt="Count", chunks=conversation.ports["chunks"].get_value())

    assert [c.kwargs["payload"]["chunk"] for c in context.emit_callback.call_args_list] == ["One. ", "Two."]


def test_program_shows_only_for_an_agent_program(graph: Any, conversation: Any, chat_home: Path) -> None:
    from haywire.api import UiState

    assert conversation.settings._effective_ui_state("program") == UiState.HIDDEN
    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    conversation.settings.endpoint = "sub"
    assert conversation.settings._effective_ui_state("program") == UiState.NORMAL


def test_the_conversation_is_not_saved_with_the_graph(conversation: Any, fake_openai: Any) -> None:
    _ask(conversation, "secret")

    assert "secret" not in repr(conversation._to_dict())


# --- An agent program ---------------------------------------------------------------------------


def test_an_agent_program_stays_open_and_remembers(agent: Any) -> None:
    assert agent.settings.program == "stopped"
    _ask(agent, "first")
    assert agent.cache.session.is_open
    assert agent.settings.program == "running"

    _ask(agent, "/recall")

    assert agent.ports["text"].get_value() == "recall: first"


def test_a_stopped_graph_stops_the_program_and_keeps_the_conversation(agent: Any) -> None:
    _ask(agent, "first")

    agent.on_shutdown(_context())
    assert agent.cache.session is None
    assert agent.settings.program == "stopped"
    assert agent.settings.turns == 1 and agent.settings.state == "ready"

    _ask(agent, "next")
    answer = agent.ports["text"].get_value()
    assert answer.startswith(TRANSCRIPT_INTRO) and "User: first" in answer and answer.endswith("next")


def test_reset_stops_the_program(agent: Any) -> None:
    _ask(agent, "first")
    session = agent.cache.session

    agent.worker(_context("reset"))

    assert not session.is_open and agent.cache.session is None
    assert agent.settings.program == "stopped" and agent.settings.state == "new"
    _ask(agent, "/recall")
    assert agent.ports["text"].get_value() == "recall: "
