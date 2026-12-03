"""The agent's model: offered by the agent, chosen by an admin, remembered in the profile.

Also the chat's quiet reconnect of the Farmhand bridge for agents that read its tools once.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from nicegui.testing import User
from nicegui.testing.user_simulation import user_simulation

from chat_support import FakeRoster, last_text, make_chat, scripted_profile, scripted_profile_toml, until
from editor_support import backends, make_context, make_state, open_editors, started, stop_all
from haybale_agents.chat import session as session_module
from haybale_agents.chat.profiles import ProfileError, load_profiles, save_profile
from haybale_agents.chat.session import FAILED, READY, RUNNING, Chat, ChatBusy, ModelChoice, model_choice
from haybale_agents.chat.transcript import NoticeEntry, TextEntry
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.states.chat_state import ChatState

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

MODELS = "small,large"


def _select(id: str, category: str | None, current: str, options: list[Any]) -> SimpleNamespace:
    return SimpleNamespace(type="select", id=id, category=category, current_value=current, options=options)


def _option(value: str, name: str) -> SimpleNamespace:
    return SimpleNamespace(value=value, name=name)


# -- reading the agent's options ---------------------------------------------------------


def test_the_model_option_is_found_by_its_category_and_nothing_else_is_offered() -> None:
    options = [
        _select("mode", "mode", "default", [_option("default", "Default"), _option("bypass", "Bypass")]),
        _select("model", "model", "sonnet", [_option("default", "Default"), _option("sonnet", "Sonnet")]),
    ]
    found = model_choice(options)
    assert found == ModelChoice("model", "sonnet", (("default", "Default"), ("sonnet", "Sonnet")))
    assert found.label("sonnet") == "Sonnet" and found.label("gone") == "gone"
    assert found.offers("default") and not found.offers("bypass")


def test_grouped_models_are_flattened_with_their_group_and_no_option_gives_none() -> None:
    group = SimpleNamespace(group="local", name="Ollama", options=[_option("ollama/qwen3:8b", "Qwen3 8B")])
    found = model_choice([_select("m", "model", "ollama/qwen3:8b", [group])])
    assert found is not None and found.choices == (("ollama/qwen3:8b", "Ollama · Qwen3 8B"),)
    assert model_choice(None) is None
    assert model_choice([_select("effort", "thought_level", "low", [_option("low", "Low")])]) is None


# -- the profile keeps it ------------------------------------------------------------------


def test_a_profile_keeps_its_model_in_the_file(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    path.write_text(scripted_profile_toml("a", "p", model='"large"'), encoding="utf-8")
    (profile,) = load_profiles(path)
    assert profile.model == "large"
    save_profile(profile, path)
    assert 'model = "large"' in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("value", ['""', "3", '"two\\nlines"'])
def test_a_wrong_model_is_refused(tmp_path: Path, value: str) -> None:
    path = tmp_path / "profiles.toml"
    path.write_text(scripted_profile_toml("a", "p", model=value), encoding="utf-8")
    with pytest.raises(ProfileError, match="'model' must be one line"):
        load_profiles(path)


# -- a chat ------------------------------------------------------------------------------------


def _notices(chat: Any) -> list[str]:
    return [e.text for e in chat.entries if isinstance(e, NoticeEntry)]


async def _report(chat: Any) -> dict[str, Any]:
    chat.send("/report", by="ada")
    await until(lambda: chat.status != RUNNING)
    return json.loads(last_text(chat))


async def _ready(chat: Any) -> None:
    chat.start(by="ada")
    await until(lambda: chat.status in (READY, FAILED))
    assert chat.status == READY, _notices(chat)


def test_the_chat_offers_the_agents_models_and_switches_on_request(
    loop_factory: Any, chat_home: Path, chat_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_MODELS", MODELS)

    async def run() -> None:
        chat, _ = make_chat(chat_project, env=("SCRIPTED_AGENT_MODELS",))
        with pytest.raises(ChatBusy):
            chat.choose_model("large")
        await _ready(chat)
        assert chat.model == ModelChoice(
            "model", "small", (("small", "Model small"), ("large", "Model large"))
        )
        with pytest.raises(KeyError):
            chat.choose_model("full-access")  # the agent's mode option is never a model
        chat.choose_model("large", by="vic")
        await until(lambda: chat.model is not None and chat.model.current == "large")
        assert "The model is now Model large (by vic)." in _notices(chat)
        assert (await _report(chat))["model"] == "large"
        chat.send("/model-update", by="ada")  # the agent switches by itself and says so
        await until(lambda: chat.status == READY)
        assert chat.model.current == "large"
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


@pytest.mark.parametrize(("wanted", "switched"), [("large", True), ("huge", False)])
def test_the_profiles_model_is_asked_for_when_the_session_opens(
    loop_factory: Any,
    chat_home: Path,
    chat_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    wanted: str,
    switched: bool,
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_MODELS", MODELS)

    async def run() -> None:
        chat, _ = make_chat(chat_project, env=("SCRIPTED_AGENT_MODELS",), model=wanted)
        await _ready(chat)
        report = await _report(chat)
        warned = [n.text for n in chat.start_notes if "no longer offers the model huge" in n.text]
        if switched:
            assert report["model"] == "large" and chat.model.current == "large" and not warned
        else:
            assert "model" not in report and chat.model.current == "small" and warned
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_an_agent_without_a_model_choice_shows_none(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project, model="large")
        await _ready(chat)
        assert chat.model is None
        assert not any("the model" in n for n in _notices(chat)), _notices(chat)
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


# -- the bridge reconnect ---------------------------------------------------------------------


@pytest.mark.parametrize("relisted", [True, False], ids=["claude-agent-acp", "other"])
def test_an_agent_that_reads_the_bridge_once_is_reconnected_quietly(
    loop_factory: Any, chat_home: Path, chat_project: Path, monkeypatch: pytest.MonkeyPatch, relisted: bool
) -> None:
    if relisted:
        monkeypatch.setitem(session_module.RELIST_BRIDGE, "scripted-agent", "/mcp reconnect farmhand")

    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        assert not any(isinstance(e, TextEntry) for e in chat.entries)  # nothing of it shows
        assert chat.conversation is not None and not chat.conversation.said_anything
        report = await _report(chat)
        assert report.get("reconnected") == (1 if relisted else None)
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_reconnect_that_does_not_end_is_cancelled_before_the_chat_is_ready(
    loop_factory: Any, chat_home: Path, chat_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(session_module.RELIST_BRIDGE, "scripted-agent", "/mcp reconnect farmhand")
    monkeypatch.setenv("SCRIPTED_AGENT_SLOW_RECONNECT", "1")

    async def run() -> None:
        profile = scripted_profile(env=("SCRIPTED_AGENT_SLOW_RECONNECT",))
        chat = Chat(
            "test",
            profile,
            project_root=chat_project,
            notify=lambda _: None,
            check_bridge=False,
            start_timeout=3.0,
        )
        await _ready(chat)
        assert any("reconnecting it to the Farmhand bridge failed" in n.text for n in chat.start_notes)
        report = await _report(chat)  # the agent's turn ended: the next one runs
        assert report["reconnected"] == 1 and report["reconnect_cancelled"] is True
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


# -- the state remembers, the editor offers ---------------------------------------------------------


@pytest.fixture(params=backends())
def anyio_backend(request: pytest.FixtureRequest) -> object:
    return request.param


@pytest.fixture
async def user() -> AsyncGenerator[User, None]:
    async with user_simulation() as u:
        yield u


@pytest.fixture
def state(chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ChatState:
    monkeypatch.setenv("SCRIPTED_AGENT_MODELS", MODELS)
    text = scripted_profile_toml("scripted", "chat-test", sandboxed=True, env='["SCRIPTED_AGENT_MODELS"]')
    return make_state(tmp_path, text, monkeypatch)


@pytest.mark.anyio
async def test_an_admin_chooses_the_model_and_the_agent_keeps_it_next_time(
    user: User, state: ChatState
) -> None:
    chat = await started(state, "scripted")
    try:
        await open_editors(user, state, make_context(state, "admin"), ChatEditor)
        await user.should_see(marker="chat-model")
        user.find(marker="chat-model").click()
        user.find("Model large").click()
        await until(lambda: chat.model is not None and chat.model.current == "large")
        assert state.profile("scripted").model == "large"
        chat.stop()
        await chat.wait_idle()
        again = state.start("scripted", by="admin")
        await until(lambda: again.status == READY)
        assert again.model is not None and again.model.current == "large"
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_the_model_menu_shows_a_model_the_agent_runs_but_does_not_list(
    user: User, state: ChatState
) -> None:
    chat = await started(state, "scripted")
    try:
        await open_editors(user, state, make_context(state, "admin"), ChatEditor)
        await user.should_see(marker="chat-model")
        chat.model = ModelChoice("model", "unlisted", (("small", "Model small"),))
        chat._changed()
        await user.should_see("unlisted")
        await user.should_see(marker="chat-prompt")  # the footer is drawn whole
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_a_model_the_agent_refuses_is_not_remembered(
    chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_MODELS", MODELS)
    monkeypatch.setenv("SCRIPTED_AGENT_REFUSE_MODEL", "large")
    env = '["SCRIPTED_AGENT_MODELS", "SCRIPTED_AGENT_REFUSE_MODEL"]'
    state = make_state(tmp_path, scripted_profile_toml("scripted", "chat-test", env=env), monkeypatch)
    chat = await started(state, "scripted")
    try:
        state.choose_model(chat.id, "large", by="admin")
        await until(lambda: chat.model_refusals == 1)
        assert chat.model is not None and chat.model.current == "small"
        assert state.profile("scripted").model is None
        assert any("did not switch to the model Model large" in n for n in _notices(chat))
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_only_an_admin_sees_the_model_choice(user: User, state: ChatState, roster: FakeRoster) -> None:
    roster.agents["chat-test"] = roster.agents["chat-edit"]
    await started(state, "scripted")
    try:
        await open_editors(user, state, make_context(state, "eve"), ChatEditor)
        await user.should_see(marker="chat-footer")
        await user.should_not_see(marker="chat-model")
    finally:
        await stop_all(state)
