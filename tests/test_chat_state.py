"""ChatState: the one shared chat from the profiles file, its signals, and its lifecycle."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

from chat_support import AGENT, process_gone, until
from haybale_agents.chat.profiles import ProfileError
from haybale_agents.chat.session import READY
from haybale_agents.chat.signals import ChatChanged
from haybale_agents.states.chat_state import SHARED_CHAT, ChatState
from haywire.api import volume_location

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
    if text is not None:
        state._profiles_path.write_text(text, encoding="utf-8")
    return state


def test_no_profile_means_no_chat(tmp_path: Path) -> None:
    assert _state(tmp_path, None).shared_chat() is None


def test_one_profile_makes_one_shared_chat(chat_home: Path, tmp_path: Path) -> None:
    state = _state(tmp_path)
    chat = state.shared_chat()
    assert chat is not None
    assert chat.id == SHARED_CHAT
    assert chat.profile.name == "scripted"
    assert state.shared_chat() is chat
    assert state.chat(SHARED_CHAT) is chat


def test_two_profiles_are_refused_for_now(tmp_path: Path) -> None:
    state = _state(tmp_path, PROFILE + PROFILE.replace("agents.scripted", "agents.other"))
    with pytest.raises(ProfileError, match="one agent profile; the file holds 2: scripted, other"):
        state.shared_chat()


def test_a_stopped_chat_takes_up_an_edited_profile(tmp_path: Path) -> None:
    state = _state(tmp_path)
    chat = state.shared_chat()
    assert chat is not None
    state.profiles_path.write_text(PROFILE.replace('"chat-test"', '"chat-other"'), encoding="utf-8")
    assert state.shared_chat() is chat
    assert chat.profile.principal == "chat-other"


def test_on_enable_adds_each_profiles_volume(chat_home: Path, tmp_path: Path) -> None:
    _state(tmp_path).on_enable()
    location = volume_location("haybale-agents:volume:scripted")
    assert location == chat_home / ".haywire" / "db" / "haybale_agents" / "volumes" / "scripted"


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
            state._notify(SHARED_CHAT)
        state._notify("other")
        await asyncio.sleep(0.15)

    asyncio.run(run(), loop_factory=loop_factory)
    assert dispatcher.signals == [ChatChanged(chat_id=SHARED_CHAT), ChatChanged(chat_id="other")]


def test_on_disable_kills_the_agents(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setattr("haybale_agents.states.chat_state._project_root", lambda: project)
    state = _state(tmp_path)

    async def run() -> None:
        chat = state.shared_chat()
        assert chat is not None
        chat.start()
        await until(lambda: chat.status == READY)
        assert chat._proc is not None
        pid = chat._proc.pid
        state.on_disable()
        await until(lambda: process_gone(pid), timeout=10)
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)
