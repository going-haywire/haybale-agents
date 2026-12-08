"""The ACP backend of the LLM nodes (agent program endpoints), against the scripted agent: no network, no model."""

from __future__ import annotations

import dataclasses
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from chat_support import SCRIPTED_RECIPE, scripted_profile

from haybale_agents.chat.profiles import profiles_path, save_profile
from haybale_agents.chat.recipes import RECIPES
from haybale_agents.llm.agent_backend import TRANSCRIPT_INTRO, AgentBackend, AgentSession
from haybale_agents.llm.backend import Cancelled, EndpointMissing, LlmError, TextRequest, Turn, open_backend
from haybale_agents.llm.endpoints import LlmEndpoint, save_endpoint
from haybale_agents.llm.node_support import endpoint_options


def _endpoint(**changes: Any) -> LlmEndpoint:
    fields: dict[str, Any] = {"name": "scripted", "label": "Scripted", "program": "scripted"}
    fields.update(changes)
    return LlmEndpoint(**fields)


def _backend(**changes: Any) -> AgentBackend:
    return AgentBackend(_endpoint(**changes), start_timeout=20)


def _ask(backend: AgentBackend, prompt: str, **request: Any) -> tuple[str, Any]:
    pieces: list[str] = []
    result = backend.complete(TextRequest(prompt=prompt, **request), on_text=pieces.append)
    assert "".join(pieces) == result.text
    return result.text, result


def test_a_sandboxed_agent_answers_a_prompt(chat_home: Path) -> None:
    text, result = _ask(_backend(), "hello there")

    assert text == "hello there"
    assert result.finish_reason == "stop" and not result.cut_off and result.notes == ()


def test_the_agent_gets_no_mcp_server_no_capability_and_its_recipe(chat_home: Path) -> None:
    text, _ = _ask(_backend(), "/report")

    report = json.loads(text)
    assert report["mcp_servers"] == []
    capabilities = report["capabilities"]
    assert capabilities["fs"] == {"readTextFile": False, "writeTextFile": False}
    assert capabilities["terminal"] is False
    assert report["meta"] == {"locked": True}  # the recipe's _meta
    assert report["env"]["SCRIPTED_LOCK"] == "on for scripted"  # the recipe's variables
    assert report["env"]["FARMHAND_PRINCIPAL"] is None  # no bridge, so no principal
    assert Path(report["cwd"]).name == "scripted"  # its own folder


def test_the_system_instructions_go_first(chat_home: Path) -> None:
    # The scripted agent joins the prompt's text blocks and echoes them: the system's comes first.
    text, _ = _ask(_backend(), "the prompt", system="SYSTEM ")
    assert text == "SYSTEM the prompt"


def test_a_variable_the_studio_lacks_is_noted(chat_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SCRIPTED_SECRET", raising=False)
    _, result = _ask(_backend(env=("SCRIPTED_SECRET",)), "hi")
    assert result.notes == ("Not set in the studio's environment, so not passed: SCRIPTED_SECRET",)


def test_an_agent_never_supports_what_acp_cannot_carry(chat_home: Path) -> None:
    endpoint = _endpoint(features=(("temperature", True), ("image_input", True)))
    assert endpoint.supports("temperature") is False  # whatever the table says
    assert endpoint.supports("max_tokens") is False
    assert endpoint.supports("image_input") is True
    assert endpoint.supports("reasoning_effort") is False
    assert endpoint.supports("structured_output") is False
    assert endpoint.supports("embeddings") is False


@pytest.mark.parametrize(("image", "expected"), [("1", True), ("0", False)])
def test_the_probe_reads_what_the_agent_takes_in_a_prompt(
    chat_home: Path, monkeypatch: pytest.MonkeyPatch, image: str, expected: bool
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_IMAGE", image)
    probe = _backend(env=("SCRIPTED_AGENT_IMAGE",)).probe()
    assert probe.features.values == {"image_input": expected}
    assert probe.features.source == "the agent's start"


def test_a_permission_request_is_refused(chat_home: Path) -> None:
    text, result = _ask(_backend(), "/permit")

    assert text == "chose no"  # the reject option
    assert result.notes == ("The agent asked 'Write hello.txt'; refused, since a node has nobody to ask",)


def test_tool_calls_and_thoughts_stay_out_of_the_answer(chat_home: Path) -> None:
    text, _ = _ask(_backend(), "/tool")
    assert text == "done"


def test_the_agents_thoughts_come_out_apart_from_the_answer(chat_home: Path) -> None:
    pieces: list[str] = []

    result = _backend().complete(TextRequest("/think"), on_text=pieces.append)

    assert result.text == "".join(pieces) == "42"
    assert result.thinking == "Six times seven."
    assert result.usage == {}


def test_each_call_is_a_new_session(chat_home: Path) -> None:
    backend = _backend()
    _ask(backend, "first")
    text, _ = _ask(backend, "/recall")
    assert text == "recall: "


# --- A conversation's session, kept open between turns ---------------------------------------------


def _turn(session: AgentSession, prompt: str, *history: Turn, **request: Any) -> str:
    return session.complete(TextRequest(prompt=prompt, history=tuple(history), **request)).text


def test_a_kept_open_session_remembers_its_turns(chat_home: Path) -> None:
    session = AgentSession(_backend(), keep_open=None)
    try:
        assert _turn(session, "first") == "first"
        assert session.is_open
        assert _turn(session, "/recall", Turn("first", "first")) == "recall: first"
    finally:
        session.close()
    assert not session.is_open


def test_system_goes_only_with_a_sessions_first_turn(chat_home: Path) -> None:
    session = AgentSession(_backend(), keep_open=None)
    try:
        assert _turn(session, "a", system="SYS ") == "SYS a"
        assert _turn(session, "b", Turn("a", "SYS a"), system="SYS ") == "b"
    finally:
        session.close()


def test_a_closed_session_starts_again_with_the_transcript(chat_home: Path) -> None:
    session = AgentSession(_backend(), keep_open=0)
    try:
        assert _turn(session, "first") == "first"
        deadline = time.monotonic() + 5
        while session.is_open and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not session.is_open  # Keep open 0: the program stops after the turn

        answer = _turn(session, "next", Turn("first", "an answer", image=True), system="SYS ")
    finally:
        session.close()
    assert (
        answer
        == "SYS " + "\n\n".join([TRANSCRIPT_INTRO, "User: first\n[image]", "Assistant: an answer"]) + "next"
    )


def test_a_session_holding_twice_the_turns_kept_starts_again(chat_home: Path) -> None:
    session = AgentSession(_backend(), keep_open=None)
    one, two = Turn("one", "one"), Turn("two", "two")
    try:
        _turn(session, "one")
        assert _turn(session, "/recall", one) == "recall: one"  # it holds 2 turns, 1 kept: still open
        answer = _turn(session, "three", two)  # it would hold 3, twice 1 kept: a new session
    finally:
        session.close()
    assert answer.startswith(TRANSCRIPT_INTRO) and "User: two" in answer and "one" not in answer


def test_a_cancelled_turn_closes_the_session(chat_home: Path) -> None:
    session = AgentSession(_backend(), keep_open=None)
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()

    with pytest.raises(Cancelled):
        session.complete(TextRequest("/slow"), cancel=cancel)
    assert not session.is_open
    assert _turn(session, "again") == "again"
    session.close()


def test_a_failed_turn_closes_the_session(chat_home: Path) -> None:
    session = AgentSession(_backend(), keep_open=None)
    _turn(session, "first")

    with pytest.raises(LlmError, match="exited"):
        _turn(session, "/exit", Turn("first", "first"))
    assert not session.is_open
    session.close()


def test_the_profiles_model_is_asked_for(chat_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_MODELS", "small,big")
    text, _ = _ask(_backend(model="big", env=("SCRIPTED_AGENT_MODELS",)), "/report")
    assert json.loads(text)["model"] == "big"

    _, result = _ask(_backend(model="gone", env=("SCRIPTED_AGENT_MODELS",)), "hi")
    assert result.notes == ("Scripted no longer offers the model gone; it used Model small",)


def test_the_identity_names_program_and_model() -> None:
    assert _backend(model="big").identity == ("agent", "scripted", "", "big")


def test_a_probe_lists_the_models_without_a_prompt(chat_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_MODELS", "small,big")
    probe = _backend(env=("SCRIPTED_AGENT_MODELS",)).probe()

    assert probe.agent == "Scripted agent 1.0" and probe.checked
    assert probe.models is not None and probe.models.current == "small"
    assert probe.models.choices == (("small", "Model small"), ("big", "Model big"))
    assert _backend().probe().models is None  # an agent with no model choice


def test_a_probe_reports_a_sign_in(chat_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_AUTH", "1")
    with pytest.raises(LlmError, match="wants you to sign in first"):
        _backend(env=("SCRIPTED_AGENT_AUTH",)).probe()


def test_the_recipes_node_options_replace_its_own(chat_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        RECIPES,
        "scripted",
        dataclasses.replace(
            SCRIPTED_RECIPE,
            node_meta={"scripted": {"locked": True, "quiet": True}},
            node_env={"LEAKED": "no"},
        ),
    )
    report = json.loads(_ask(_backend(), "/report")[0])
    assert report["meta"] == {"locked": True, "quiet": True}
    assert report["env"]["LEAKED"] == "no" and report["env"]["SCRIPTED_LOCK"] == "on for scripted"


def test_cancel_ends_the_call(chat_home: Path) -> None:
    cancel = threading.Event()
    seen: list[str] = []

    def take(piece: str) -> None:
        seen.append(piece)
        cancel.set()  # once the agent is working

    started = time.monotonic()
    with pytest.raises(Cancelled):
        _backend().complete(TextRequest(prompt="/slow"), cancel=cancel, on_text=take)
    assert seen == ["working"]
    assert time.monotonic() - started < 15


def test_an_agent_that_exits_fails_the_call(chat_home: Path) -> None:
    with pytest.raises(LlmError, match=r"scripted: the agent exited \(code 3\).*exiting on request"):
        _ask(_backend(), "/exit")


def test_an_agent_that_ends_the_turn_itself_fails_the_call(chat_home: Path) -> None:
    with pytest.raises(LlmError, match="ended the turn without an answer"):
        _ask(_backend(), "/give-up")


def test_an_agent_that_wants_a_sign_in_fails_the_call(
    chat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_AUTH", "1")
    with pytest.raises(LlmError, match=r"wants you to sign in first \(scripted login\)"):
        _ask(_backend(env=("SCRIPTED_AGENT_AUTH",)), "hi")


def test_a_missing_program_fails_the_call(chat_home: Path) -> None:
    with pytest.raises(LlmError, match="is not on the studio's PATH"):
        _ask(_backend(path="/nowhere/scripted-agent"), "hi")


def test_another_agent_than_the_recipes_is_refused(chat_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(RECIPES, "scripted", dataclasses.replace(SCRIPTED_RECIPE, agent="someone-else"))
    with pytest.raises(LlmError, match="not Scripted: Haywire's Scripted recipe would turn nothing off"):
        _ask(_backend(), "hi")


def test_a_recipe_that_names_the_session_needs_the_title(
    chat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(RECIPES, "scripted", dataclasses.replace(SCRIPTED_RECIPE, names_session=True))
    text, _ = _ask(_backend(), "/report")
    assert json.loads(text)["title"] == "Haywire conversation"

    monkeypatch.setenv("SCRIPTED_AGENT_NO_TITLE", "1")
    with pytest.raises(LlmError, match="did not take a title"):
        _ask(_backend(env=("SCRIPTED_AGENT_NO_TITLE",)), "hi")


# --- resolving a name -----------------------------------------------------------------------


def _save_all(path: Path) -> None:
    save_endpoint(_endpoint(name="sub"), path)
    save_endpoint(LlmEndpoint("local", "Local", "http://localhost:11434/v1", "qwen3:8b"), path)
    save_profile(scripted_profile(sandboxed=True, name="chat-one"), path)


def test_open_backend_resolves_an_agent_program_never_a_chat_agent(chat_home: Path) -> None:
    path = profiles_path()
    _save_all(path)

    backend = open_backend("sub", path)
    assert isinstance(backend, AgentBackend) and backend.endpoint.name == "sub"
    assert open_backend("local", path).identity[0] == "endpoint"
    with pytest.raises(EndpointMissing, match="'chat-one' is a chat agent, not an LLM endpoint"):
        open_backend("chat-one", path)
    with pytest.raises(EndpointMissing, match="no LLM endpoint named 'gone'"):
        open_backend("gone", path)


def test_the_picker_offers_every_endpoint_and_no_chat_agent(chat_home: Path) -> None:
    _save_all(profiles_path())
    assert endpoint_options() == ["sub", "local"]


def test_an_unknown_program_cannot_answer() -> None:
    with pytest.raises(LlmError, match="no recipe for the program 'nope'"):
        AgentBackend(_endpoint(program="nope"))
