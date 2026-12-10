"""Ask LLM, Stream LLM and LLM Chunk Event, placed in a graph, against a fake OpenAI-compatible server."""

from __future__ import annotations

import importlib
import threading
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from llm_support import Reply

from haybale_agents.chat.profiles import profiles_path
from haybale_agents.llm.backend import EndpointMissing, LlmError
from haybale_agents.llm.endpoints import LlmEndpoint, save_endpoint

pytestmark = pytest.mark.integration

ASK = ("haybale_agents.nodes.ask_llm", "AskLlmNode")
STREAM = ("haybale_agents.nodes.stream_llm", "StreamLlmNode")
EVENT = ("haybale_agents.nodes.llm_chunk_event", "LlmChunkEventNode")


@pytest.fixture
def graph(library_system: Any) -> Any:
    from haywire.api.workbench import BaseGraph
    from haywire.core.graph.scheduler import SyncScheduler

    return BaseGraph(filestem="LLM Test Graph", validation_scheduler=SyncScheduler())


@pytest.fixture
def endpoint(chat_home: Path, fake_openai: Any) -> LlmEndpoint:
    """The fake server as endpoint ``fake``, in this test's own profiles file."""
    found = LlmEndpoint("fake", "Fake", fake_openai.base_url, "fake-model", timeout_s=5)
    save_endpoint(found, profiles_path())
    return found


def _node(graph: Any, module: str, name: str) -> Any:
    cls = getattr(importlib.import_module(module), name)
    wrapper = graph.create_node_wrapper(cls.class_identity.registry_key, position=(0, 0))
    assert wrapper is not None and isinstance(wrapper.node, cls)
    return wrapper.node


def _context(pin: str = "") -> MagicMock:
    context = MagicMock()
    context.control_pin = pin
    context.cancel = None
    return context


def _warnings(node: Any) -> list[str]:
    return [w.message for w in node.wrapper.state.warnings if w.kind in ("llm", "llm-features")]


# --- Ask LLM ------------------------------------------------------------------------------------


def test_ask_gives_out_the_whole_answer(graph: Any, endpoint: LlmEndpoint, fake_openai: Any) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.temperature = 0.3
    fake_openai.reply = ["The answer ", "is 42."]

    node.settings.system = "Be brief"
    node.worker(_context(), prompt="What is it?")

    assert node.ports["text"].get_value() == "The answer is 42."
    body = fake_openai.requests[-1]["body"]
    assert body["messages"][0] == {"role": "system", "content": "Be brief"}
    assert body["temperature"] == 0.3 and "max_tokens" not in body


def test_ask_keeps_its_answer_and_asks_again_only_on_a_change(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    fake_openai.reply = ["first"]
    node.worker(_context(), prompt="Q")

    fake_openai.reply = ["second"]
    node.worker(_context(), prompt="Q")  # a graph opened or run again: no new call
    assert node.ports["text"].get_value() == "first"
    assert len(fake_openai.requests) == 1

    node.worker(_context(), prompt="Q, again")
    assert node.ports["text"].get_value() == "second"
    node.settings.max_tokens = 10
    node.worker(_context(), prompt="Q, again")
    assert len(fake_openai.requests) == 3


def test_ask_with_an_empty_prompt_asks_nothing(graph: Any, endpoint: LlmEndpoint, fake_openai: Any) -> None:
    node = _node(graph, *ASK)
    node.worker(_context(), prompt="  ")

    assert node.ports["text"].get_value() == ""
    assert fake_openai.requests == []


def test_ask_without_an_endpoint_warns_and_asks_nothing(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)

    node.worker(_context(), prompt="Q")  # no error: a step not taken yet

    assert node.ports["text"].get_value() == ""
    assert fake_openai.requests == []
    assert _warnings(node) == [
        "Pick an LLM endpoint in the node's settings, or add it under LLM endpoints in the Agents editor"
    ]
    node.settings.endpoint = "fake"
    node.worker(_context(), prompt="Q")
    assert _warnings(node) == []


def test_system_is_a_setting_that_promotes_every_way(graph: Any) -> None:
    from haywire.api import Promotable

    node = _node(graph, *ASK)
    assert "system" not in node.ports  # no inlet of its own any more
    descriptor = type(node.settings).__dict__.get("system") or type(node.settings).system
    assert getattr(descriptor, "promotable", Promotable.ALL) == Promotable.ALL


def test_a_missing_endpoint_is_an_error_never_another_endpoint(graph: Any, endpoint: LlmEndpoint) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "gpt-at-work"

    with pytest.raises(EndpointMissing, match="no LLM endpoint named 'gpt-at-work' on this machine"):
        node.worker(_context(), prompt="Q")


def test_ask_through_an_agent_program(graph: Any, chat_home: Path) -> None:
    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    node = _node(graph, *ASK)
    node.settings.endpoint = "sub"
    node.settings.max_tokens = 50

    node.settings.system = "SYSTEM "
    node.worker(_context(), prompt="the prompt")

    assert node.ports["text"].get_value() == "SYSTEM the prompt"
    assert _warnings(node) == ["Max tokens: Sub does not support it, so it is not sent"]


def test_ask_and_stream_share_the_endpoints_program_until_the_graph_stops(
    graph: Any, chat_home: Path
) -> None:
    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    ask, stream = _node(graph, *ASK), _node(graph, *STREAM)
    ask.settings.endpoint = stream.settings.endpoint = "sub"
    assert ask.settings.program == stream.settings.program == "stopped"

    ask.worker(_context(), prompt="/pid")
    assert ask.settings.program == "running"
    stream.worker(_context("ask"), prompt="/pid")
    assert ask.ports["text"].get_value().split()[0] == stream.ports["text"].get_value().split()[0]
    assert stream.settings.program == "running"

    ask.on_shutdown(_context())
    assert stream.settings.program == "running"  # Stream LLM still holds it
    stream.on_shutdown(_context())
    assert ask.settings.program == stream.settings.program == "stopped"


def test_program_shows_only_for_an_agent_program(graph: Any, endpoint: LlmEndpoint) -> None:
    from haywire.api import UiState

    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    for node in (_node(graph, *ASK), _node(graph, *STREAM)):
        assert node.settings._effective_ui_state("program") == UiState.NORMAL
        node.settings.endpoint = "fake"
        assert node.settings._effective_ui_state("program") == UiState.HIDDEN
        node.settings.endpoint = "sub"
        assert node.settings._effective_ui_state("program") == UiState.NORMAL


def test_a_chat_agent_is_a_node_error_never_a_fallback(graph: Any, chat_home: Path) -> None:
    from chat_support import scripted_profile

    from haybale_agents.chat.profiles import save_profile

    save_profile(scripted_profile(sandboxed=True, name="chat-one"), profiles_path())
    node = _node(graph, *ASK)
    node.settings.endpoint = "chat-one"

    with pytest.raises(EndpointMissing, match="'chat-one' is a chat agent"):
        node.worker(_context(), prompt="Q")


def test_an_http_error_is_a_node_error_with_the_reason(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    fake_openai.reply = Reply(status=404, body={"error": {"message": "model 'fake-model' not found"}})

    with pytest.raises(LlmError, match="HTTP 404.*model 'fake-model' not found"):
        node.worker(_context(), prompt="Q")


def test_a_cut_off_answer_warns_on_the_card(graph: Any, endpoint: LlmEndpoint, fake_openai: Any) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    fake_openai.reply = Reply(pieces=["Once"], finish_reason="length")

    node.worker(_context(), prompt="A story")
    assert _warnings(node) == ["The answer was cut off at Max tokens"]

    fake_openai.reply = ["Done."]
    node.worker(_context(), prompt="Another story")
    assert _warnings(node) == []


def test_a_stopping_graph_ends_the_call(graph: Any, endpoint: LlmEndpoint, fake_openai: Any) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    fake_openai.reply = Reply(pieces=["never"], delay_s=30)
    context = _context()
    context.cancel = threading.Event()
    threading.Timer(0.3, context.cancel.set).start()

    assert node.worker(context, prompt="Q") is None
    assert not hasattr(node.store, "answer")


def test_the_endpoint_picker_lists_this_machines_endpoints(graph: Any, endpoint: LlmEndpoint) -> None:
    from haybale_agents.llm.node_support import endpoint_options

    save_endpoint(LlmEndpoint("other", "Other", "http://127.0.0.1:9/v1", "m"), profiles_path())
    assert endpoint_options() == ["fake", "other"]


# --- Stream LLM and LLM Chunk Event -----------------------------------------------------------


def _subscribed(graph: Any, listeners: int = 1) -> tuple[Any, list[Any]]:
    stream = _node(graph, *STREAM)
    events = [_node(graph, *EVENT) for _ in range(listeners)]
    for event in events:
        edge = graph.create_edge_wrapper(event.node_id, "listen_callback", stream.node_id, "chunks")
        assert edge is not None and edge.state.is_valid()
    stream.settings.endpoint = "fake"
    return stream, events


def test_stream_sends_each_sentence_to_every_listener(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    stream, events = _subscribed(graph, listeners=2)
    fake_openai.reply = ["Hello the", "re. How are", " you? Fi", "ne"]
    context = _context("ask")

    assert stream.worker(context, prompt="Hi", chunks=stream.ports["chunks"].get_value()) == "done"

    payloads = [call.kwargs["payload"] for call in context.emit_callback.call_args_list]
    # One emit per chunk, naming every listener: each gets each chunk.
    assert {frozenset(call.kwargs["event_name"]) for call in context.emit_callback.call_args_list} == {
        frozenset(event.node_id for event in events)
    }
    assert payloads == [
        {"chunk": "Hello there. ", "text": "Hello there. ", "index": 0, "last": False},
        {"chunk": "How are you? ", "text": "Hello there. How are you? ", "index": 1, "last": False},
        {"chunk": "Fine", "text": "Hello there. How are you? Fine", "index": 2, "last": True},
    ]
    assert stream.ports["text"].get_value() == "Hello there. How are you? Fine"


def test_stream_ends_with_an_empty_last_chunk_when_nothing_is_left(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    stream, (event,) = _subscribed(graph)
    event.chunking.split = "piece"
    fake_openai.reply = ["a", "b"]
    context = _context("ask")

    stream.worker(context, prompt="Hi", chunks=stream.ports["chunks"].get_value())

    chunks = [
        (c.kwargs["payload"]["chunk"], c.kwargs["payload"]["last"])
        for c in context.emit_callback.call_args_list
    ]
    assert chunks == [("a", False), ("b", False), ("", True)]


def test_each_listener_gets_the_answer_cut_by_its_own_split(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    stream, (voice, display, also_voice) = _subscribed(graph, listeners=3)
    display.chunking.split = "word"
    fake_openai.reply = ["One two. Thr", "ee"]
    context = _context("ask")

    stream.worker(context, prompt="Hi", chunks=stream.ports["chunks"].get_value())

    got: dict[str, list[tuple[str, int, bool]]] = {}
    for call in context.emit_callback.call_args_list:
        payload = call.kwargs["payload"]
        for name in call.kwargs["event_name"]:
            got.setdefault(name, []).append((payload["chunk"], payload["index"], payload["last"]))
    sentences = [("One two. ", 0, False), ("Three", 1, True)]
    assert got[voice.node_id] == sentences
    assert got[also_voice.node_id] == sentences  # same Split: one emit names both
    assert got[display.node_id] == [("One ", 0, False), ("two. ", 1, False), ("Three", 2, True)]


def test_a_new_split_is_published_on_listen(graph: Any) -> None:
    event = _node(graph, *EVENT)
    assert event.ports["listen_callback"].get_value().split == "sentence"

    event.chunking.split = "line"
    assert event.ports["listen_callback"].get_value().split == "line"
    assert event.ports["listen_callback"].get_value().name == event.node_id


def test_stream_without_a_listener_still_gives_the_answer(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    stream = _node(graph, *STREAM)
    stream.settings.endpoint = "fake"
    context = _context("ask")

    assert stream.worker(context, prompt="Hi") == "done"
    context.emit_callback.assert_not_called()
    assert stream.ports["text"].get_value() == "Hello"


def test_stream_asks_again_on_every_ask(graph: Any, endpoint: LlmEndpoint, fake_openai: Any) -> None:
    stream = _node(graph, *STREAM)
    stream.settings.endpoint = "fake"
    stream.worker(_context("ask"), prompt="Hi")
    stream.worker(_context("ask"), prompt="Hi")

    assert len(fake_openai.requests) == 2


def test_stream_warns_on_an_empty_prompt_or_no_endpoint(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    stream = _node(graph, *STREAM)

    assert stream.worker(_context("ask"), prompt="Hi") is None
    assert _warnings(stream)[0].startswith("Pick an LLM endpoint")
    stream.settings.endpoint = "fake"
    assert stream.worker(_context("ask"), prompt="") is None
    assert _warnings(stream) == ["No prompt: connect or type one"]
    assert fake_openai.requests == []


def test_the_chunk_event_puts_the_chunk_on_its_outlets(graph: Any) -> None:
    event = _node(graph, *EVENT)
    context = _context()
    context.trigger.payload = {"chunk": "Hi. ", "text": "Hi. ", "index": 0, "last": True}

    assert event.worker(context) == "chunk_ready"
    assert event.ports["chunk"].get_value() == "Hi. "
    assert event.ports["text"].get_value() == "Hi. "
    assert event.ports["index"].get_value() == 0
    assert event.ports["last"].get_value() is True
    assert event.ports["listen_callback"].get_value().name == event.node_id
    assert event.event_subscription.event_name == event.node_id


def test_the_chunk_event_ignores_another_payload(graph: Any) -> None:
    event = _node(graph, *EVENT)
    context = _context()
    context.trigger.payload = {"audio": object()}

    assert event.worker(context) is None


def test_a_chunk_event_connects_only_to_stream_llm(graph: Any) -> None:
    event = _node(graph, *EVENT)
    ask = _node(graph, *ASK)

    edge = graph.create_edge_wrapper(event.node_id, "listen_callback", ask.node_id, "prompt")
    assert edge is None or not edge.state.is_valid()


# --- What the endpoint supports ------------------------------------------------------------------


def _with_features(fake_openai: Any, *features: tuple[str, bool]) -> None:
    save_endpoint(
        LlmEndpoint("fake", "Fake", fake_openai.base_url, "fake-model", timeout_s=5, features=features),
        profiles_path(),
    )


@pytest.mark.parametrize("module", [ASK, STREAM])
def test_a_setting_the_endpoint_does_not_support_is_left_out_with_a_warning(
    graph: Any, chat_home: Path, fake_openai: Any, module: tuple[str, str]
) -> None:
    _with_features(fake_openai, ("temperature", False), ("max_tokens", True))
    node = _node(graph, *module)
    node.settings.endpoint = "fake"
    node.settings.temperature = 0.3
    node.settings.max_tokens = 40

    node.worker(_context(), prompt="Q")

    body = fake_openai.requests[-1]["body"]
    assert "temperature" not in body and body["max_tokens"] == 40  # the call still runs
    assert node.ports["text"].get_value() == "Hello"
    assert _warnings(node) == ["Temperature: Fake does not support it, so it is not sent"]


def test_a_refused_unknown_setting_is_named_with_where_to_mark_it(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.temperature = 0.3
    node.settings.max_tokens = 40
    fake_openai.reply = Reply(
        status=400, body={"error": {"message": "Unsupported parameter: 'temperature'"}}
    )

    with pytest.raises(LlmError) as raised:
        node.worker(_context(), prompt="Q")

    message = str(raised.value)
    assert message.startswith("Temperature: Fake refused the request (Unsupported parameter: 'temperature')")
    assert "Agents editor → LLM endpoints → Fake → Edit → Features" in message


def test_a_refusal_that_names_nothing_names_every_unknown_setting_sent(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _with_features(fake_openai, ("temperature", True))
    node = _node(graph, *STREAM)
    node.settings.endpoint = "fake"
    node.settings.temperature = 0.3
    node.settings.max_tokens = 40
    fake_openai.reply = Reply(status=422, body={"detail": "bad request"})

    with pytest.raises(LlmError, match=r"^Max tokens: Fake refused the request \(bad request\)\. If it"):
        node.worker(_context(), prompt="Q")


def test_a_refusal_without_an_unknown_setting_stays_the_servers_error(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _with_features(fake_openai, ("temperature", True))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.temperature = 0.3
    fake_openai.reply = Reply(status=400, body={"error": {"message": "prompt too long"}})

    with pytest.raises(LlmError, match=r"^fake: .*HTTP 400.*prompt too long"):
        node.worker(_context(), prompt="Q")


def test_marking_a_setting_not_supported_asks_again_without_it(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.temperature = 0.3
    node.worker(_context(), prompt="Q")
    assert fake_openai.requests[-1]["body"]["temperature"] == 0.3

    _with_features(fake_openai, ("temperature", False))
    node.worker(_context(), prompt="Q")

    posts = [r for r in fake_openai.requests if r["method"] == "POST"]
    assert len(posts) == 2 and "temperature" not in posts[-1]["body"]


def test_a_kept_answer_still_warns_about_a_setting_left_out(graph: Any, chat_home: Path) -> None:
    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    node = _node(graph, *ASK)
    node.settings.endpoint = "sub"
    node.worker(_context(), prompt="the prompt")
    assert _warnings(node) == []

    node.settings.temperature = 0.4  # left out, so the request is the same: the kept answer
    node.worker(_context(), prompt="the prompt")
    assert node.ports["text"].get_value() == "the prompt"
    assert _warnings(node) == ["Temperature: Sub does not support it, so it is not sent"]

    node.settings.temperature = None
    node.worker(_context(), prompt="the prompt")
    assert _warnings(node) == []


def test_a_kept_answer_keeps_its_cut_off_warning(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    fake_openai.reply = Reply(pieces=["Once"], finish_reason="length")
    node.worker(_context(), prompt="A story")
    node.worker(_context(), prompt="A story")

    assert len([r for r in fake_openai.requests if r["method"] == "POST"]) == 1
    assert _warnings(node) == ["The answer was cut off at Max tokens"]


# --- The check while the settings change (no run, no call) ---------------------------------------


def _state(node: Any, name: str) -> Any:
    return node.settings._effective_ui_state(name)


@pytest.mark.parametrize("module", [ASK, STREAM])
def test_a_setting_the_endpoint_does_not_support_is_greyed_out_while_empty(
    graph: Any, chat_home: Path, fake_openai: Any, module: tuple[str, str]
) -> None:
    from haywire.api import UiState

    _with_features(fake_openai, ("temperature", False))
    node = _node(graph, *module)
    assert _state(node, "temperature") == UiState.NORMAL  # no endpoint picked: nothing known

    node.settings.endpoint = "fake"

    assert _state(node, "temperature") == UiState.DISABLED
    assert _state(node, "max_tokens") == UiState.NORMAL  # unknown: it may be sent
    assert _warnings(node) == []
    assert fake_openai.requests == []


@pytest.mark.parametrize("module", [ASK, STREAM])
def test_a_set_setting_the_endpoint_does_not_support_warns_as_soon_as_it_is_set(
    graph: Any, chat_home: Path, fake_openai: Any, module: tuple[str, str]
) -> None:
    from haywire.api import UiState

    _with_features(fake_openai, ("temperature", False))
    node = _node(graph, *module)
    node.settings.temperature = 0.3  # set before the endpoint, so it stays editable to clear it
    node.settings.endpoint = "fake"

    assert _state(node, "temperature") == UiState.NORMAL
    assert _warnings(node) == ["Temperature: Fake does not support it, so it is not sent"]

    node.settings.temperature = None

    assert _state(node, "temperature") == UiState.DISABLED
    assert _warnings(node) == []
    assert fake_openai.requests == []


def test_another_endpoint_checks_the_settings_again(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    from haywire.api import UiState

    _with_features(fake_openai, ("temperature", True))
    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    node = _node(graph, *ASK)
    node.settings.temperature = 0.3
    node.settings.endpoint = "sub"

    assert _warnings(node) == ["Temperature: Sub does not support it, so it is not sent"]
    assert _state(node, "max_tokens") == UiState.DISABLED  # an agent program never takes it

    node.settings.endpoint = "fake"

    assert _warnings(node) == []
    assert _state(node, "max_tokens") == UiState.NORMAL


def test_an_endpoint_not_on_this_machine_marks_nothing(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    from haywire.api import UiState

    _with_features(fake_openai, ("temperature", False))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.endpoint = "gpt-at-work"  # the run says it is missing

    assert _state(node, "temperature") == UiState.NORMAL
    assert _warnings(node) == []


@pytest.mark.parametrize("module", [ASK, STREAM])
def test_opening_a_graph_checks_its_settings(
    graph: Any, chat_home: Path, fake_openai: Any, module: tuple[str, str]
) -> None:
    from haywire.api import UiState

    _with_features(fake_openai, ("temperature", False), ("max_tokens", False))
    saved = _node(graph, *module)
    saved.settings.endpoint = "fake"
    saved.settings.temperature = 0.3
    data = saved._to_dict()

    cls = getattr(importlib.import_module(module[0]), module[1])
    opened = graph.create_node_wrapper(cls.class_identity.registry_key, node_data=data).node

    assert _warnings(opened) == ["Temperature: Fake does not support it, so it is not sent"]
    assert _state(opened, "max_tokens") == UiState.DISABLED
    assert fake_openai.requests == []


def test_a_run_says_it_once(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    _with_features(fake_openai, ("temperature", False))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.temperature = 0.3

    node.worker(_context(), prompt="Q")
    node.worker(_context(), prompt="Q")  # the kept answer

    assert _warnings(node) == ["Temperature: Fake does not support it, so it is not sent"]


# --- Structured output ----------------------------------------------------------------------------

SCHEMA = (
    '{"type": "object", "properties": {"mood": {"enum": ["good", "bad"]}, "score": {"type": "integer"}},'
    ' "required": ["mood", "score"]}'
)


def test_a_schema_is_sent_and_the_answer_comes_out_as_data(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _with_features(fake_openai, ("structured_output", True))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.schema = SCHEMA
    fake_openai.reply = ['{"mood": "good", ', '"score": 7}']

    node.worker(_context(), prompt="How was it?")

    body = fake_openai.requests[-1]["body"]
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"]["required"] == ["mood", "score"]
    assert "messages" in body and body["messages"] == [{"role": "user", "content": "How was it?"}]
    assert node.ports["data"].get_value() == {"mood": "good", "score": 7}
    assert node.ports["text"].get_value() == '{"mood": "good", "score": 7}'
    assert _warnings(node) == []


def test_without_a_schema_nothing_changes_and_data_is_empty(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.worker(_context(), prompt="Q")

    assert "response_format" not in fake_openai.requests[-1]["body"]
    assert node.ports["data"].get_value() == {}


def test_an_answer_that_does_not_fit_warns_and_gives_empty_data(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _with_features(fake_openai, ("structured_output", True))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.schema = SCHEMA
    fake_openai.reply = ['{"mood": "meh", "score": 7}']

    node.worker(_context(), prompt="Q")

    assert node.ports["data"].get_value() == {}
    assert node.ports["text"].get_value() == '{"mood": "meh", "score": 7}'
    (warning,) = _warnings(node)
    assert warning.startswith(
        "Data is empty: the answer does not fit the Schema at mood: 'meh' is not one of"
    )

    node.worker(_context(), prompt="Q")  # the kept answer keeps its warning, and asks nothing
    assert len([r for r in fake_openai.requests if r["method"] == "POST"]) == 1
    assert _warnings(node) == [warning]


def test_an_answer_that_is_not_json_warns(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    _with_features(fake_openai, ("structured_output", True))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.schema = SCHEMA
    fake_openai.reply = ["Sorry, no."]

    node.worker(_context(), prompt="Q")

    assert node.ports["data"].get_value() == {}
    assert _warnings(node) == ["Data is empty: the answer is not a JSON object"]


def test_a_schema_that_is_not_valid_is_a_node_error(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.schema = '{"type": "array"}'

    with pytest.raises(LlmError, match="^Schema: the answer must be an object"):
        node.worker(_context(), prompt="Q")
    assert not [r for r in fake_openai.requests if r["method"] == "POST"]


def test_a_server_that_does_not_support_it_is_asked_in_the_prompt(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _with_features(fake_openai, ("structured_output", False))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.system = "Be fair"
    node.settings.schema = SCHEMA
    fake_openai.reply = ['Here it is:\n```json\n{"mood": "bad", "score": 2}\n```']

    node.worker(_context(), prompt="Q")

    body = fake_openai.requests[-1]["body"]
    assert "response_format" not in body
    system = body["messages"][0]["content"]
    assert system.startswith("Be fair\n\nAnswer with a single JSON object") and '"required"' in system
    assert node.ports["data"].get_value() == {"mood": "bad", "score": 2}
    assert _warnings(node) == [
        "Schema: Fake does not enforce it, so the node asks for it in the prompt and checks the answer"
    ]


def test_a_schema_not_supported_is_never_greyed_out(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    from haywire.api import UiState

    _with_features(fake_openai, ("structured_output", False))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"

    assert _state(node, "schema") == UiState.NORMAL
    assert _warnings(node) == []
    node.settings.schema = SCHEMA
    assert _warnings(node) == [
        "Schema: Fake does not enforce it, so the node asks for it in the prompt and checks the answer"
    ]


def test_a_refused_schema_of_unknown_support_is_named(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.schema = SCHEMA
    fake_openai.reply = Reply(status=400, body={"error": {"message": "response_format is not supported"}})

    with pytest.raises(LlmError) as raised:
        node.worker(_context(), prompt="Q")

    message = str(raised.value)
    assert message.startswith("Schema: Fake refused the request (response_format is not supported)")
    assert "Agents editor → LLM endpoints → Fake → Edit → Features" in message


def test_an_agent_program_is_asked_in_the_prompt(graph: Any, chat_home: Path) -> None:
    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    node = _node(graph, *ASK)
    node.settings.endpoint = "sub"
    node.settings.schema = SCHEMA

    node.worker(_context(), prompt='/answer {"mood": "good", "score": 3}')

    assert node.ports["data"].get_value() == {"mood": "good", "score": 3}
    assert _warnings(node) == [
        "Schema: Sub does not enforce it, so the node asks for it in the prompt and checks the answer"
    ]

    node.worker(_context(), prompt="echo")  # the scripted agent echoes what it got: the instructions first
    text = node.ports["text"].get_value()
    assert text.startswith("Answer with a single JSON object") and text.endswith("echo")
    assert node.ports["data"].get_value() == {}


def test_stream_llm_has_no_schema(graph: Any, endpoint: LlmEndpoint, fake_openai: Any) -> None:
    node = _node(graph, *STREAM)
    node.settings.endpoint = "fake"
    node.worker(_context(), prompt="Q")

    assert not hasattr(node.settings, "schema")
    assert "response_format" not in fake_openai.requests[-1]["body"]


# --- The small settings, Usage and Thinking (#25) ---------------------------------------------------

_USAGE = {
    "prompt_tokens": 12,
    "completion_tokens": 80,
    "total_tokens": 92,
    "completion_tokens_details": {"reasoning_tokens": 40},
}


@pytest.mark.parametrize("module", [ASK, STREAM])
def test_the_small_settings_reach_the_server(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any, module: tuple[str, str]
) -> None:
    node = _node(graph, *module)
    node.settings.endpoint = "fake"
    node.settings.top_p = 0.9
    node.settings.seed = 7
    node.settings.stop = "###\n\nEND"
    node.settings.reasoning_effort = "low"

    node.worker(_context(), prompt="Q")

    body = fake_openai.requests[-1]["body"]
    assert (body["top_p"], body["seed"], body["stop"], body["reasoning_effort"]) == (
        0.9,
        7,
        ["###", "END"],
        "low",
    )


def test_the_default_reasoning_effort_sends_none(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    assert node.settings.reasoning_effort == "default"

    node.worker(_context(), prompt="Q")

    body = fake_openai.requests[-1]["body"]
    for name in ("top_p", "seed", "stop", "reasoning_effort"):
        assert name not in body


@pytest.mark.parametrize("module", [ASK, STREAM])
def test_usage_and_thinking_are_written_after_the_call(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any, module: tuple[str, str]
) -> None:
    node = _node(graph, *module)
    node.settings.endpoint = "fake"
    fake_openai.reply = Reply(pieces=["42"], thinking=["Six ", "times seven."], usage=_USAGE)

    node.worker(_context(), prompt="Q")

    assert node.ports["text"].get_value() == "42"
    assert node.settings.usage == "prompt=12 completion=80 total=92 reasoning=40"
    assert node.settings.thinking == "Six times seven."


def test_a_kept_answer_keeps_its_usage_and_thinking(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    fake_openai.reply = Reply(pieces=["42"], thinking=["Hmm."], usage=_USAGE)
    node.worker(_context(), prompt="Q")
    node.settings.usage = ""
    node.settings.thinking = ""

    node.worker(_context(), prompt="Q")

    assert len([r for r in fake_openai.requests if r["method"] == "POST"]) == 1
    assert node.settings.usage == "prompt=12 completion=80 total=92 reasoning=40"
    assert node.settings.thinking == "Hmm."


def test_writing_usage_and_thinking_asks_nothing_again(graph: Any, endpoint: LlmEndpoint) -> None:
    node = _node(graph, *ASK)
    node.run_again = MagicMock()

    node.settings.usage = "total=3"
    node.settings.thinking = "Hmm."
    node.run_again.assert_not_called()

    node.settings.seed = 3
    node.run_again.assert_called_once()


def test_a_new_seed_asks_again(graph: Any, endpoint: LlmEndpoint, fake_openai: Any) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.worker(_context(), prompt="Q")
    node.worker(_context(), prompt="Q")
    node.settings.seed = 1
    node.worker(_context(), prompt="Q")

    assert len([r for r in fake_openai.requests if r["method"] == "POST"]) == 2


def test_a_failed_call_leaves_no_usage_of_an_earlier_one(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    node = _node(graph, *STREAM)
    node.settings.endpoint = "fake"
    fake_openai.reply = Reply(pieces=["42"], thinking=["Hmm."], usage=_USAGE)
    node.worker(_context(), prompt="Q")
    fake_openai.reply = Reply(status=500, body={"error": "down"})

    with pytest.raises(LlmError):
        node.worker(_context(), prompt="Q")

    assert node.settings.usage == "" and node.settings.thinking == ""


@pytest.mark.parametrize("field", ["usage", "thinking"])
def test_usage_and_thinking_promote_to_config_or_an_outlet_never_an_inlet(graph: Any, field: str) -> None:
    from haywire.api import PortType
    from haywire.core.node.promotion import eligible_promotion_directions

    node = _node(graph, *ASK)
    descriptor = getattr(type(node.settings), field)

    assert set(eligible_promotion_directions(descriptor)) == {PortType.OUTLET, PortType.CONFIG}


def test_a_promoted_usage_outlet_carries_the_counts_of_this_run(
    graph: Any, endpoint: LlmEndpoint, fake_openai: Any
) -> None:
    from haywire.api import PortType
    from haywire.core.node.promotion import promote_setting

    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    promote_setting(node, "settings", "usage", PortType.OUTLET)
    promote_setting(node, "settings", "thinking", PortType.OUTLET)
    [usage] = [p for pid, p in node.ports.items() if pid.endswith("usage")]
    [thinking] = [p for pid, p in node.ports.items() if pid.endswith("thinking")]
    fake_openai.reply = Reply(pieces=["42"], thinking=["Hmm."], usage=_USAGE)

    node.worker(_context(), prompt="Q")

    assert usage.get_value() == "prompt=12 completion=80 total=92 reasoning=40"
    assert thinking.get_value() == "Hmm."


def test_an_agent_program_gives_its_thoughts_and_leaves_out_the_small_settings(
    graph: Any, chat_home: Path
) -> None:
    from haywire.api import UiState

    save_endpoint(LlmEndpoint("sub", "Sub", program="scripted"), profiles_path())
    node = _node(graph, *ASK)
    node.settings.endpoint = "sub"
    for name in ("top_p", "seed", "stop", "reasoning_effort"):
        assert _state(node, name) == UiState.DISABLED  # greyed out while empty
    node.settings.seed = 3
    node.settings.reasoning_effort = "high"

    node.worker(_context(), prompt="/think")

    assert node.ports["text"].get_value() == "42"
    assert node.settings.thinking == "Six times seven."
    assert node.settings.usage == ""
    assert _warnings(node) == [
        "Seed: Sub does not support it, so it is not sent",
        "Reasoning effort: Sub does not support it, so it is not sent",
    ]


def test_a_refused_unknown_stop_is_named(graph: Any, endpoint: LlmEndpoint, fake_openai: Any) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.stop = "END"
    fake_openai.refuse = {"stop"}

    with pytest.raises(LlmError, match=r"^Stop sequences: Fake refused the request \(Unrecognized"):
        node.worker(_context(), prompt="Q")
