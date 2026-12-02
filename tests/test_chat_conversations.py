"""Stored conversations with the scripted agent: restart, resume, load, a fresh start, switching."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from chat_support import AGENT, FakeRoster, last_text, process_gone, until
from haybale_agents.chat.access import read_principals
from haybale_agents.chat.session import FAILED, READY, RUNNING, STOPPED, Chat
from haybale_agents.chat.transcript import USER, NoticeEntry, TextEntry
from haybale_agents.states.chat_state import ChatRefused, ChatState

pytestmark = [pytest.mark.unit, pytest.mark.timeout(90)]

PROFILE = f"""
[agents.scripted]
label = "Scripted"
command = [{sys.executable!r}, {str(AGENT)!r}]
principal = "chat-test"
env = ["SCRIPTED_AGENT_SESSIONS", "SCRIPTED_AGENT_STORE"]
"""


def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offers: str = "resume") -> ChatState:
    """A state as a studio start makes it: same profiles file, same folder of conversations."""
    monkeypatch.setenv("SCRIPTED_AGENT_SESSIONS", offers)
    monkeypatch.setenv("SCRIPTED_AGENT_STORE", str(tmp_path / "agent-sessions.json"))
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    monkeypatch.setattr("haybale_agents.states.chat_state._project_root", lambda: project)
    state = ChatState()
    state._profiles_path = tmp_path / "profiles.toml"
    state._profiles_path.write_text(PROFILE, encoding="utf-8")
    state._conversations_dir = tmp_path / "conversations"
    return state


async def _ready(chat: Chat) -> None:
    await until(lambda: chat.status in (READY, FAILED))
    assert chat.status == READY, [e.text for e in chat.entries if isinstance(e, NoticeEntry)]


async def _turn(chat: Chat, text: str) -> None:
    chat.send(text, by="ada")
    await until(lambda: chat.status != RUNNING)


async def _stop(chat: Chat) -> None:
    chat.stop()
    await chat.wait_idle()


def _notices(chat: Chat) -> list[NoticeEntry]:
    return [e for e in chat.entries if isinstance(e, NoticeEntry)]


async def _first_run(state: ChatState) -> str:
    """Start a new conversation, say ``first`` and stop: what the studio had before it restarted."""
    chat = state.start("scripted", by="ada", new=True)
    await _ready(chat)
    await _turn(chat, "first")
    await _stop(chat)
    state.flush()
    assert chat.conversation is not None
    return chat.conversation.id


@pytest.mark.parametrize("offers", ["resume", "load", "load-late"])
def test_after_a_restart_the_agent_picks_the_conversation_up(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offers: str
) -> None:
    async def run() -> None:
        conversation_id = await _first_run(_state(tmp_path, monkeypatch, offers))
        state = _state(tmp_path, monkeypatch, offers)  # the studio started again
        (stored,) = state.conversations("scripted").conversations
        assert stored.id == conversation_id and stored.name == "first"
        chat = state.start("scripted", by="ada", conversation=conversation_id)
        await _ready(chat)
        assert chat.picked_up is True
        assert "The agent picked up the conversation where it left off." in [
            n.text for n in chat.start_notes
        ]
        await asyncio.sleep(0.4)  # a late replayed chunk would arrive now
        users = [e.text for e in chat.entries if isinstance(e, TextEntry) and e.kind == USER]
        assert users == ["first"]  # the replay of session/load is not shown twice
        assert not any("replayed" in getattr(e, "text", "") for e in chat.entries)
        await _turn(chat, "/recall")
        assert last_text(chat) == "recall: first"
        await _stop(chat)

    asyncio.run(run(), loop_factory=loop_factory)


def test_an_agent_that_cannot_pick_up_starts_fresh_and_says_so(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        conversation_id = await _first_run(_state(tmp_path, monkeypatch, ""))
        state = _state(tmp_path, monkeypatch, "")
        chat = state.start("scripted", by="ada", conversation=conversation_id)
        await _ready(chat)
        assert chat.picked_up is False
        warnings = [n.text for n in _notices(chat) if n.tone == "warning"]
        assert any("starts fresh and does not know the conversation above" in w for w in warnings)
        assert any("neither session/resume nor session/load" in w for w in warnings)
        assert "first" in [e.text for e in chat.entries if isinstance(e, TextEntry)]  # still shown
        await _turn(chat, "/recall")
        assert last_text(chat) == "recall: "
        await _stop(chat)
        # The fresh session is the one picked up next time.
        assert chat.conversation is not None
        stored = state.store.get(conversation_id)
        assert stored is not None and stored.session_id == chat.session_id

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_session_the_agent_lost_or_another_agent_had_starts_fresh(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        conversation_id = await _first_run(_state(tmp_path, monkeypatch))
        (tmp_path / "agent-sessions.json").write_text("{}", encoding="utf-8")  # the agent's data wiped
        state = _state(tmp_path, monkeypatch)
        chat = state.start("scripted", by="ada", conversation=conversation_id)
        await _ready(chat)
        assert any("could not pick up its session" in n.text for n in _notices(chat))
        await _stop(chat)
        state.flush()

        path = state.store.path(conversation_id)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["agent_name"] = "other-agent"
        path.write_text(json.dumps(data), encoding="utf-8")
        state = _state(tmp_path, monkeypatch)
        chat = state.start("scripted", by="ada", conversation=conversation_id)
        await _ready(chat)
        assert any("was had with other-agent" in n.text for n in _notices(chat))
        await _stop(chat)

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_conversation_is_stored_from_its_first_prompt_within_a_second(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state(tmp_path, monkeypatch)

    async def run() -> None:
        chat = state.start("scripted", by="ada", new=True)
        await _ready(chat)
        assert chat.conversation is not None
        path = state.store.path(chat.conversation.id)
        await asyncio.sleep(1.3)
        assert not path.exists()  # nothing said yet: nothing stored
        chat.send("/slow", by="ada")
        await until(lambda: last_text(chat) == "working")
        await until(path.exists, timeout=3)  # while the turn still runs
        assert chat.status == RUNNING
        stored = state.store.get(chat.conversation.id)
        assert (
            stored is not None and stored.agent == "scripted" and stored.project == str(tmp_path / "project")
        )
        assert stored.session_id == chat.session_id and stored.agent_name == "scripted-agent"
        chat.cancel()
        await until(lambda: chat.status == READY)
        await _stop(chat)

    asyncio.run(run(), loop_factory=loop_factory)


def test_the_agents_title_names_the_conversation_until_an_admin_renames_it(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state(tmp_path, monkeypatch)

    async def run() -> None:
        chat = state.start("scripted", by="ada", new=True)
        await _ready(chat)
        await _turn(chat, "hello there")
        assert chat.conversation is not None and chat.conversation.name == "hello there"
        await _turn(chat, "/title")
        assert chat.conversation.name == "Scripted title"
        state.rename(chat.conversation.id, "Ada's name")
        await _turn(chat, "/title")
        assert chat.conversation.name == "Ada's name"
        await _stop(chat)
        conversation_id = chat.conversation.id
        state.close("scripted")
        state.rename(conversation_id, "")  # not open: the file is renamed
        stored = state.store.get(conversation_id)
        assert stored is not None and stored.title is None and stored.name == "Scripted title"

    asyncio.run(run(), loop_factory=loop_factory)


def test_open_shows_the_picker_only_when_conversations_are_stored(
    loop_factory: Any, roster: FakeRoster, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    roster.agents["chat-test"] = roster.agents["chat-view"]

    async def run() -> None:
        state = _state(tmp_path, monkeypatch)
        chat = state.open("scripted", by="ada")  # nothing stored: a new conversation starts
        await _ready(chat)
        await _turn(chat, "first")
        await _stop(chat)
        state.close("scripted")

        state = _state(tmp_path, monkeypatch)
        chat = state.open("scripted", by="ada")
        assert chat.conversation is None and chat.status == STOPPED and chat._proc is None
        principals = read_principals()
        assert [c.id for c in state.visible_chats("ada", principals)] == ["scripted"]
        assert state.visible_chats("eve", principals) == []  # the picker is an admin's
        (stored,) = state.conversations("scripted").conversations
        state.start("scripted", by="ada", conversation=stored.id)
        await _ready(chat)
        assert [c.id for c in state.visible_chats("eve", read_principals())] == ["scripted"]
        await _stop(chat)

    asyncio.run(run(), loop_factory=loop_factory)


def test_continuing_another_conversation_stops_the_open_one_and_keeps_it(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state(tmp_path, monkeypatch)

    async def run() -> None:
        chat = state.start("scripted", by="ada", new=True)
        await _ready(chat)
        await _turn(chat, "one")
        assert chat.conversation is not None
        first = chat.conversation.id
        pid = chat._proc.pid if chat._proc is not None else 0
        state.start("scripted", by="eve", new=True)
        await until(lambda: chat.conversation is not None and chat.conversation.id != first)
        await _ready(chat)
        assert process_gone(pid)
        assert "(started by eve)" in chat.start_notes[-1].text
        await _turn(chat, "two")
        state.start("scripted", by="ada", conversation=first)
        await until(lambda: chat.conversation is not None and chat.conversation.id == first)
        await _ready(chat)
        await _turn(chat, "/recall")
        assert last_text(chat) == "recall: one"
        names = sorted(c.name for c in state.conversations("scripted").conversations)
        assert names == ["one", "two"]
        await _stop(chat)

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_conversation_of_another_agent_or_gone_is_refused(
    chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state(tmp_path, monkeypatch)
    with pytest.raises(ChatRefused, match="no longer stored"):
        state.start("scripted", conversation="f" * 32)


def test_deleting_the_open_conversation_stops_the_agent_and_goes_back_to_the_picker(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state(tmp_path, monkeypatch)

    async def run() -> None:
        chat = state.start("scripted", by="ada", new=True)
        await _ready(chat)
        await _turn(chat, "one")
        assert chat.conversation is not None
        conversation_id = chat.conversation.id
        state.flush()
        state.delete_conversation(conversation_id)
        await until(lambda: chat.conversation is None)
        await chat.wait_idle()
        assert chat.status == STOPPED and chat.entries == []
        state.flush()
        assert not state.store.path(conversation_id).exists()
        assert state.conversations("scripted").conversations == []

    asyncio.run(run(), loop_factory=loop_factory)


def test_closing_keeps_the_conversation_and_deleting_the_profile_deletes_it(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state(tmp_path, monkeypatch)

    async def run() -> None:
        chat = state.start("scripted", by="ada", new=True)
        await _ready(chat)
        await _turn(chat, "keep me")
        state.close("scripted")
        await chat.wait_idle()
        (stored,) = state.conversations("scripted").conversations
        assert stored.name == "keep me"
        assert state.conversation_count("scripted") == 1
        state.delete_profile("scripted")
        assert state.conversations("scripted").conversations == []

    asyncio.run(run(), loop_factory=loop_factory)


def test_flush_stores_what_changed_since_the_last_write(
    loop_factory: Any, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What ``on_disable`` and the exit hook do: a change still waiting is not lost."""
    state = _state(tmp_path, monkeypatch)

    async def run() -> str:
        chat = state.start("scripted", by="ada", new=True)
        await _ready(chat)
        await _turn(chat, "one")
        chat.entries.append(NoticeEntry(text="said just before the exit"))
        state._notify("scripted")
        state.on_disable()  # flushes, then kills the agent
        await chat.wait_idle()
        assert chat.conversation is not None
        return chat.conversation.id

    conversation_id = asyncio.run(run(), loop_factory=loop_factory)
    stored = ChatState()
    stored._conversations_dir = tmp_path / "conversations"
    conversation = stored.store.get(conversation_id)
    assert conversation is not None
    assert "said just before the exit" in [getattr(e, "text", "") for e in conversation.entries]
