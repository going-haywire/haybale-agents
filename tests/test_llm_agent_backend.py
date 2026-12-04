"""The ACP backend of the LLM nodes, against the scripted agent: no network, no model."""

from __future__ import annotations

import dataclasses
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from chat_support import AGENT, SCRIPTED_RECIPE, scripted_profile

from haybale_agents.chat.profiles import AgentProfile, profiles_path, save_profile
from haybale_agents.chat.recipes import RECIPES
from haybale_agents.llm.agent_backend import AgentBackend, serves_nodes
from haybale_agents.llm.backend import Cancelled, EndpointMissing, LlmError, TextRequest, open_backend
from haybale_agents.llm.endpoints import LlmEndpoint, save_endpoint
from haybale_agents.llm.node_support import endpoint_options


def _backend(**changes: Any) -> AgentBackend:
    changes.setdefault("env", ())
    return AgentBackend(scripted_profile(sandboxed=True, **changes), start_timeout=20)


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


def test_temperature_and_max_tokens_are_noted_not_sent(chat_home: Path) -> None:
    _, result = _ask(_backend(), "hi", temperature=0.2)
    assert result.notes == ("Temperature and Max tokens do not reach an agent; it answers with its own",)


def test_a_permission_request_is_refused(chat_home: Path) -> None:
    text, result = _ask(_backend(), "/permit")

    assert text == "chose no"  # the reject option
    assert result.notes == ("The agent asked 'Write hello.txt'; refused, since a node has nobody to ask",)


def test_tool_calls_and_thoughts_stay_out_of_the_answer(chat_home: Path) -> None:
    text, _ = _ask(_backend(), "/tool")
    assert text == "done"


def test_each_call_is_a_new_session(chat_home: Path) -> None:
    backend = _backend()
    _ask(backend, "first")
    text, _ = _ask(backend, "/recall")
    assert text == "recall: "


def test_the_profiles_model_is_asked_for(chat_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_MODELS", "small,big")
    text, _ = _ask(_backend(model="big", env=("SCRIPTED_AGENT_MODELS",)), "/report")
    assert json.loads(text)["model"] == "big"

    _, result = _ask(_backend(model="gone", env=("SCRIPTED_AGENT_MODELS",)), "hi")
    assert result.notes == ("Scripted no longer offers the model gone; it used Model small",)


def test_the_identity_names_program_and_model() -> None:
    assert _backend(model="big").identity == ("agent", "scripted", "", "big")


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


def test_an_open_agent_cannot_answer_a_node() -> None:
    open_profile = scripted_profile()  # another program, by its command: Open
    assert not serves_nodes(open_profile)
    assert not serves_nodes(scripted_profile(program="scripted", sandboxed=False, command=()))
    assert serves_nodes(scripted_profile(sandboxed=True))
    with pytest.raises(LlmError, match="'scripted' is Open"):
        AgentBackend(open_profile)


# --- resolving a name -----------------------------------------------------------------------


def _save_agents(path: Path) -> None:
    save_profile(scripted_profile(sandboxed=True, name="sub"), path)
    save_profile(scripted_profile(name="open-one"), path)
    save_endpoint(LlmEndpoint("local", "Local", "http://localhost:11434/v1", "qwen3:8b"), path)


def test_open_backend_resolves_an_agent_or_refuses_an_open_one(chat_home: Path) -> None:
    path = profiles_path()
    _save_agents(path)

    backend = open_backend("sub", path)
    assert isinstance(backend, AgentBackend) and backend.profile.name == "sub"
    assert open_backend("local", path).identity[0] == "endpoint"
    with pytest.raises(LlmError, match="'open-one' is Open") as found:
        open_backend("open-one", path)
    assert not isinstance(found.value, EndpointMissing)  # an error of its own, never a fallback
    with pytest.raises(EndpointMissing, match="no LLM endpoint or agent named 'gone'"):
        open_backend("gone", path)


def test_the_picker_offers_endpoints_then_sandboxed_agents(chat_home: Path) -> None:
    _save_agents(profiles_path())
    assert endpoint_options() == ["local", "sub"]


def test_the_scripted_agent_runs_with_this_interpreter() -> None:
    profile: AgentProfile = scripted_profile(sandboxed=True)
    assert profile.argv == (sys.executable, str(AGENT))
