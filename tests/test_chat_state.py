"""ChatState: chats started by profile, several at once, who sees them, signals, lifecycle."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

from chat_support import (
    AGENT,
    FakeRoster,
    last_text,
    process_gone,
    scripted_profile,
    scripted_profile_toml,
    until,
)
from haybale_agents.chat.access import read_principals
from haybale_agents.chat.session import READY
from haybale_agents.chat.signals import ChatChanged, ConversationsChanged, ProfilesChanged
from haybale_agents.states.chat_state import ChatRefused, ChatState
from haywire.api import list_volumes
from haywire.api.workbench import AccessTier

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

PROFILE = f"""
[agents.scripted]
label = "Scripted"
command = [{sys.executable!r}, {str(AGENT)!r}]
principal = "chat-test"
"""


class _Dispatcher:
    def __init__(self) -> None:
        self.signals: list[Any] = []

    def broadcast(self, signal: Any) -> None:
        self.signals.append(signal)


def _state(tmp_path: Path, text: str | None = PROFILE) -> ChatState:
    state = ChatState()
    state._profiles_path = tmp_path / "profiles.toml"
    state._conversations_dir = tmp_path / "conversations"
    if text is not None:
        state._profiles_path.write_text(text, encoding="utf-8")
    return state


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    monkeypatch.setattr("haybale_agents.states.chat_state._project_root", lambda: project)
    return project


def test_no_chat_runs_until_an_admin_starts_one(tmp_path: Path) -> None:
    state = _state(tmp_path)
    assert state.chats == {}
    assert state.visible_chats("ada", None) == []


def test_an_unknown_profile_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ChatRefused, match="No agent profile is named 'nope'"):
        _state(tmp_path).start("nope")


def test_an_unknown_principal_fails_in_the_studio_before_the_agent_starts(
    roster: FakeRoster, chat_home: Path, tmp_path: Path
) -> None:
    state = _state(tmp_path, scripted_profile_toml("lost", "chat-missing"))
    with pytest.raises(ChatRefused, match="'chat-missing' is not in the roster"):
        state.start("lost")
    assert state.chats == {}


def test_two_agents_run_side_by_side_and_each_user_sees_those_their_tier_reaches(
    loop_factory: Any, roster: FakeRoster, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(tmp_path, monkeypatch)
    state = _state(
        tmp_path,
        scripted_profile_toml("viewer", "chat-view", own_tools='"locked"')
        + scripted_profile_toml("admin", "chat-admin"),
    )

    async def run() -> None:
        viewer = state.start("viewer", by="ada")
        admin = state.start("admin", by="ada")
        try:
            await until(lambda: viewer.status == READY and admin.status == READY)
            assert state.start("viewer") is viewer  # a running chat is returned as it is
            principals = read_principals()
            assert [c.id for c in state.visible_chats("ada", principals)] == ["viewer", "admin"]
            assert [c.id for c in state.visible_chats("vic", principals)] == ["viewer"]
            viewer.send("hello viewer", by="vic")
            admin.send("hello admin", by="ada")
            await until(lambda: "hello viewer" in last_text(viewer) and "hello admin" in last_text(admin))
            roster.agents["chat-view"] = AccessTier.EDIT  # demoted below the agent: vic loses it
            assert state.visible_chats("vic", read_principals()) == []
        finally:
            for chat in (viewer, admin):
                chat.stop()
                await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_chat_that_starts_again_takes_up_the_edited_profile_and_keeps_its_transcript(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(tmp_path, monkeypatch)
    state = _state(tmp_path)

    async def run() -> None:
        chat = state.start("scripted")
        await until(lambda: chat.status == READY)
        chat.stop()
        await chat.wait_idle()
        before = list(chat.entries)
        assert before  # "Stopped."
        state.profiles_path.write_text(PROFILE.replace('"Scripted"', '"Renamed"'), encoding="utf-8")
        assert state.start("scripted") is chat
        assert chat.profile.label == "Renamed"
        await until(lambda: chat.status == READY)
        assert chat.entries == before  # the start's notes go above the prompt, not into it
        assert chat.start_notes
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_close_stops_the_agent_and_drops_the_chat(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(tmp_path, monkeypatch)
    state = _state(tmp_path)

    async def run() -> None:
        chat = state.start("scripted")
        await until(lambda: chat.status == READY)
        assert chat._proc is not None
        pid = chat._proc.pid
        state.close("scripted")
        assert state.chat("scripted") is None
        await chat.wait_idle()
        await until(lambda: process_gone(pid), timeout=10)

    asyncio.run(run(), loop_factory=loop_factory)


def test_saving_and_deleting_a_profile_send_profiles_changed(chat_home: Path, tmp_path: Path) -> None:
    state = _state(tmp_path, None)
    dispatcher = _Dispatcher()
    state._dispatcher = lambda: dispatcher  # type: ignore[assignment]
    profile = scripted_profile(name="new")
    state.save_profile(profile, new=True)
    assert [p.name for p in state.profiles()] == ["new"]
    assert not [v for v in list_volumes() if v.owner == "haybale-agents"]  # its own folder is no volume
    state.delete_profile("new")
    assert state.profiles() == []
    assert dispatcher.signals == [ProfilesChanged(), ConversationsChanged(agent="new"), ProfilesChanged()]


def test_on_enable_adds_no_volume(chat_home: Path, tmp_path: Path) -> None:
    _state(tmp_path).on_enable()
    assert not [v for v in list_volumes() if v.owner == "haybale-agents"]


def test_on_enable_leaves_a_broken_file_to_the_chat(tmp_path: Path) -> None:
    _state(tmp_path, "[agents.x\n").on_enable()


def test_changes_are_sent_as_one_signal_per_50_ms(
    loop_factory: Any, chat_home: Path, tmp_path: Path
) -> None:
    state = _state(tmp_path)
    dispatcher = _Dispatcher()
    state._dispatcher = lambda: dispatcher  # type: ignore[assignment]

    async def run() -> None:
        for _ in range(20):
            state._notify("scripted")
        state._notify("other")
        await asyncio.sleep(0.15)

    asyncio.run(run(), loop_factory=loop_factory)
    assert dispatcher.signals == [ChatChanged(chat_id="scripted"), ChatChanged(chat_id="other")]


def test_on_disable_kills_the_agents(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _project(tmp_path, monkeypatch)
    state = _state(tmp_path)

    async def run() -> None:
        chat = state.start("scripted")
        await until(lambda: chat.status == READY)
        assert chat._proc is not None
        pid = chat._proc.pid
        state.on_disable()
        await until(lambda: process_gone(pid), timeout=10)
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)
