"""The Agents editor's conversation list: the line under each agent, its acts, the leftovers."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from nicegui import ui
from nicegui.testing import User
from nicegui.testing.user_simulation import user_simulation

from chat_support import last_text, scripted_profile_toml, until
from editor_support import backends, make_context, make_state, open_editors, started, stop_all
from haybale_agents.chat.history import Conversation, EntryCache
from haybale_agents.chat.session import READY
from haybale_agents.chat.signals import ShowChat
from haybale_agents.chat.transcript import TextEntry
from haybale_agents.editors.agents_editor import AgentsEditor
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.editors.conversation_list import count_text, when
from haybale_agents.llm.endpoints import LlmEndpoint, save_endpoint
from haybale_agents.states.chat_state import ChatState
from haywire.api.workbench import Reveal, hui

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

PROFILES = scripted_profile_toml("scripted", "chat-test", label='"Scripted"') + scripted_profile_toml(
    "other", "chat-test"
)


@pytest.fixture(params=backends())
def anyio_backend(request: pytest.FixtureRequest) -> object:
    return request.param


@pytest.fixture
async def user() -> AsyncGenerator[User, None]:
    async with user_simulation() as u:
        yield u


@pytest.fixture
def state(chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ChatState:
    return make_state(tmp_path, PROFILES, monkeypatch)


def _stored(
    state: ChatState,
    text: str,
    *,
    agent: str = "scripted",
    project: str | None = None,
    at: str | None = None,
) -> str:
    """Store a conversation of ``agent`` whose first prompt is ``text``; return its id.

    ``project`` ``None`` is the open project.
    """
    conversation = Conversation(
        agent=agent,
        project=project if project is not None else state.current_project(),
        entries=[TextEntry(kind="user", text=text, by="ada"), TextEntry(kind="agent", text=f"echo: {text}")],
    )
    if at is not None:
        conversation.updated_at = at
    state.store.write(
        EntryCache().to_dict(conversation, conversation.entries), 0
    )  # older than any state write
    return conversation.id


async def _open(user: User, state: ChatState, *with_chat: type) -> tuple[object, AgentsEditor]:
    context = make_context(state, None)
    _, editors = await open_editors(user, state, context, AgentsEditor, *with_chat)
    return context, editors[0]


# ----------------------------------------------------------------------
# The line
# ----------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_line_counts_an_agents_conversations_and_unfolds_them(
    user: User, state: ChatState
) -> None:
    first = _stored(state, "first words", at="2026-11-01T10:00:00+00:00")
    second = _stored(state, "second words", at="2026-11-02T10:00:00+00:00")
    await _open(user, state)
    await user.should_see(marker="agent-conversations-scripted-text", content="2 conversations")
    await user.should_not_see(marker="agent-conversations-other")  # none stored: no line
    await user.should_not_see(marker="agent-conversation-list-scripted")
    user.find(marker="agent-conversations-scripted").click()
    await user.should_see(marker="agent-conversation-list-scripted")
    await user.should_see(marker=f"conv-name-{first}", content="first words")
    await user.should_see(marker=f"conv-name-{second}", content="second words")
    for act in ("copy", "rename", "delete", "continue"):
        await user.should_see(marker=f"conv-{act}-{first}")
    user.find(marker="agent-conversations-scripted").click()
    await user.should_not_see(marker="agent-conversation-list-scripted")


@pytest.mark.anyio
async def test_an_llm_endpoint_row_gets_no_line(user: User, state: ChatState) -> None:
    save_endpoint(LlmEndpoint("qwen", "Qwen", "http://localhost:11434/v1", "qwen3:8b"), state.profiles_path)
    _stored(state, "words")
    await _open(user, state)
    await user.should_see(marker="endpoint-row-qwen")
    await user.should_see(marker="agent-conversations-scripted")
    await user.should_not_see(marker="agent-conversations-qwen")


@pytest.mark.anyio
async def test_the_open_project_comes_first_and_show_all_lists_the_others(
    user: User, state: ChatState
) -> None:
    here = _stored(state, "in this project")
    away = _stored(state, "in another project", project="/somewhere/else")
    await _open(user, state)
    await user.should_see(marker="agent-conversations-scripted-text", content="2 conversations")
    user.find(marker="agent-conversations-scripted").click()
    await user.should_see(marker=f"conv-{here}")
    await user.should_not_see(marker=f"conv-{away}")
    user.find(marker="agent-conversations-scripted-all").click()
    await user.should_see(marker=f"conv-{away}")
    await user.should_see("in else")


# ----------------------------------------------------------------------
# The acts
# ----------------------------------------------------------------------


@pytest.mark.anyio
async def test_copy_puts_the_transcript_on_the_clipboard(
    user: User, state: ChatState, monkeypatch: pytest.MonkeyPatch
) -> None:
    conversation_id = _stored(state, "copy me")
    copied: list[str] = []

    async def fake_copy(text: str) -> None:
        copied.append(text)

    monkeypatch.setattr(hui, "perform_copy", fake_copy)
    await _open(user, state)
    user.find(marker="agent-conversations-scripted").click()
    user.find(marker=f"conv-copy-{conversation_id}").click()
    await until(lambda: bool(copied))
    assert copied[0].startswith("# copy me · chat with scripted\n")
    assert "**ada:**\n\ncopy me" in copied[0]
    assert "echo: copy me" in copied[0]


@pytest.mark.anyio
async def test_rename_in_place_stores_the_name(user: User, state: ChatState) -> None:
    conversation_id = _stored(state, "old words")
    await _open(user, state)
    user.find(marker="agent-conversations-scripted").click()
    user.find(marker=f"conv-rename-{conversation_id}").click()
    user.find(marker=f"conv-title-input-{conversation_id}").clear().type("A better name")
    user.find(marker=f"conv-title-save-{conversation_id}").click()
    await user.should_see(marker=f"conv-name-{conversation_id}", content="A better name")
    stored = state.store.get(conversation_id)
    assert stored is not None and stored.title == "A better name"


@pytest.mark.anyio
async def test_a_name_too_long_is_refused_and_the_field_stays(user: User, state: ChatState) -> None:
    conversation_id = _stored(state, "old words")
    await _open(user, state)
    user.find(marker="agent-conversations-scripted").click()
    user.find(marker=f"conv-rename-{conversation_id}").click()
    user.find(marker=f"conv-title-input-{conversation_id}").clear().type("x" * 121)
    user.find(marker=f"conv-title-save-{conversation_id}").click()
    await user.should_see("A name is one line of at most 120 characters.")
    await user.should_see(marker=f"conv-title-input-{conversation_id}")
    stored = state.store.get(conversation_id)
    assert stored is not None and stored.title is None


@pytest.mark.anyio
async def test_delete_asks_and_removes_the_conversation(user: User, state: ChatState) -> None:
    conversation_id = _stored(state, "to delete")
    _stored(state, "to keep")
    await _open(user, state)
    user.find(marker="agent-conversations-scripted").click()
    user.find(marker=f"conv-delete-{conversation_id}").click()
    await user.should_see("The conversation is gone for everyone who sees Scripted.")
    assert state.store.path(conversation_id).exists()  # nothing before the answer
    user.find(kind=ui.button, content="Delete").click()
    await until(lambda: not state.store.path(conversation_id).exists())
    await user.should_not_see(marker=f"conv-{conversation_id}")
    await user.should_see(marker="agent-conversations-scripted-text", content="1 conversation")


@pytest.mark.anyio
async def test_deleting_the_open_conversation_stops_its_agent_first(user: User, state: ChatState) -> None:
    chat = await started(state, "scripted")
    try:
        chat.send("hello", by="admin")
        await until(lambda: chat.status == READY and "hello" in last_text(chat))
        assert chat.conversation is not None
        conversation_id = chat.conversation.id
        state.flush()
        await _open(user, state, ChatEditor)
        user.find(marker="agent-conversations-scripted").click()
        await user.should_see(marker=f"conv-stop-{conversation_id}")  # its agent runs on it
        user.find(marker=f"conv-delete-{conversation_id}").click()
        await user.should_see("Its agent stops.")
        user.find(kind=ui.button, content="Delete").click()
        await until(lambda: chat.conversation is None and not chat.alive)
        assert not state.store.path(conversation_id).exists()
        await user.should_see(marker="chat-picker")  # the chat is back on the picker
        await user.should_not_see(marker="agent-conversations-scripted")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_continue_starts_the_agent_on_the_conversation_and_shows_its_chat(
    user: User, state: ChatState
) -> None:
    conversation_id = _stored(state, "earlier words")
    try:
        context, _ = await _open(user, state, ChatEditor)
        user.find(marker="agent-conversations-scripted").click()
        user.find(marker=f"conv-continue-{conversation_id}").click()
        chat = state.chat("scripted")
        assert chat is not None
        await until(lambda: chat.status == READY)
        assert chat.conversation is not None and chat.conversation.id == conversation_id
        assert Reveal(editor=ChatEditor) in context.session.publish.__self__.published  # type: ignore[attr-defined]
        assert ShowChat(chat_id="scripted") in context.session.publish.__self__.published  # type: ignore[attr-defined]
        await user.should_see(marker="chat-title", content="earlier words")
        await user.should_see(marker=f"conv-stop-{conversation_id}")  # its agent runs on it
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_the_running_conversation_offers_stop_in_place_of_continue(
    user: User, state: ChatState
) -> None:
    chat = await started(state, "scripted")
    try:
        chat.send("hello", by="admin")
        await until(lambda: chat.status == READY and "hello" in last_text(chat))
        assert chat.conversation is not None
        conversation_id = chat.conversation.id
        await _open(user, state)
        user.find(marker="agent-conversations-scripted").click()
        await user.should_see(marker=f"conv-stop-{conversation_id}")
        await user.should_not_see(marker=f"conv-continue-{conversation_id}")
        user.find(marker=f"conv-stop-{conversation_id}").click()
        await until(lambda: not chat.alive)
        # the chat keeps it open, stopped; the list redraws once the stop's signal lands (slow on macOS CI)
        await user.should_see(marker=f"conv-continue-{conversation_id}", retries=50)
        await user.should_not_see(marker=f"conv-stop-{conversation_id}")
        user.find(marker=f"conv-continue-{conversation_id}").click()
        await until(lambda: chat.status == READY)
        assert chat.conversation is not None and chat.conversation.id == conversation_id
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_continue_while_a_turn_runs_asks_first(user: User, state: ChatState) -> None:
    other = _stored(state, "the other one")
    chat = await started(state, "scripted")
    try:
        await _open(user, state)
        chat.send("/slow", by="admin")
        await until(lambda: last_text(chat) == "working")
        user.find(marker="agent-conversations-scripted").click()
        user.find(marker=f"conv-continue-{other}").click()
        await user.should_see("A turn is running; it stops.")
        assert chat.conversation is not None and chat.conversation.id != other  # nothing before the answer
        user.find(kind=ui.button, content="Open").click()
        await until(
            lambda: chat.status == READY and chat.conversation is not None and chat.conversation.id == other
        )
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_continuing_another_projects_conversation_asks_first(user: User, state: ChatState) -> None:
    away = _stored(state, "far away", project="/somewhere/else")
    try:
        await _open(user, state)
        user.find(marker="agent-conversations-scripted").click()
        user.find(marker="agent-conversations-scripted-all").click()
        user.find(marker=f"conv-continue-{away}").click()
        await user.should_see("It was had in the project else")
        assert state.chat("scripted") is None
        user.find(kind=ui.button, content="Open").click()
        await until(lambda: (c := state.chat("scripted")) is not None and c.status == READY)
    finally:
        await stop_all(state)


# ----------------------------------------------------------------------
# Live sync
# ----------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_list_follows_changes_made_elsewhere(user: User, state: ChatState) -> None:
    first = _stored(state, "first words")
    await _open(user, state)
    await user.should_see(marker="agent-conversations-scripted-text", content="1 conversation")
    user.find(marker="agent-conversations-scripted").click()
    state.rename(first, "Renamed elsewhere")
    await user.should_see(marker=f"conv-name-{first}", content="Renamed elsewhere")
    chat = await started(state, "scripted")
    try:
        chat.send("a new one", by="admin")
        await until(lambda: chat.status == READY and "a new one" in last_text(chat))
        await user.should_see(marker="agent-conversations-scripted-text", content="2 conversations")
        state.delete_conversation(first)
        await user.should_not_see(marker=f"conv-{first}")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_a_folded_count_follows_a_new_conversation(user: User, state: ChatState) -> None:
    await _open(user, state)
    await user.should_not_see(marker="agent-conversations-scripted")
    chat = await started(state, "scripted")
    try:
        chat.send("the first", by="admin")
        await until(lambda: chat.status == READY and "the first" in last_text(chat))
        await user.should_see(marker="agent-conversations-scripted-text", content="1 conversation")
    finally:
        await stop_all(state)


# ----------------------------------------------------------------------
# Leftovers
# ----------------------------------------------------------------------


@pytest.mark.anyio
async def test_conversations_of_a_profile_gone_from_the_file_are_listed_for_copy_and_delete(
    user: User, state: ChatState
) -> None:
    leftover = _stored(state, "from a removed agent", agent="removed")
    _stored(state, "kept with its agent")
    await _open(user, state)
    await user.should_see(
        marker="agent-conversations-leftover-text", content="1 conversation of deleted agents"
    )
    user.find(marker="agent-conversations-leftover").click()
    await user.should_see(marker=f"conv-{leftover}")
    await user.should_see("with removed")
    await user.should_see(marker=f"conv-copy-{leftover}")
    await user.should_not_see(marker=f"conv-rename-{leftover}")
    await user.should_not_see(marker=f"conv-continue-{leftover}")
    user.find(marker=f"conv-delete-{leftover}").click()
    user.find(kind=ui.button, content="Delete").click()
    await until(lambda: not state.store.path(leftover).exists())
    await user.should_not_see(marker="agent-conversations-leftover")


@pytest.mark.anyio
async def test_a_broken_profiles_file_makes_no_conversation_a_leftover(user: User, state: ChatState) -> None:
    conversation_id = _stored(state, "kept")
    state.profiles_path.write_text("[agents.x]\nprincipal = 'p'\n", encoding="utf-8")
    await _open(user, state)
    await user.should_see(marker="agents-file-error")
    await user.should_not_see(marker="agent-conversations-leftover")
    assert state.store.path(conversation_id).exists()


@pytest.mark.anyio
async def test_deleting_an_agent_points_to_the_list_under_its_row(user: User, state: ChatState) -> None:
    _stored(state, "will go")
    await _open(user, state)
    user.find(marker="agent-delete-scripted").click()
    await user.should_see("copy a transcript first from the list under its row")


# ----------------------------------------------------------------------
# Words
# ----------------------------------------------------------------------


def test_count_and_time_in_words() -> None:
    assert count_text(1) == "1 conversation"
    assert count_text(3) == "3 conversations"
    assert when("not a time") == "not a time"
    assert when("2020-01-02T10:00:00+00:00").endswith("2020")


# ----------------------------------------------------------------------
# The state's listing
# ----------------------------------------------------------------------


@pytest.mark.anyio
async def test_an_open_conversation_is_listed_before_its_file_lands_and_not_once_deleted(
    state: ChatState,
) -> None:
    chat = await started(state, "scripted")
    try:
        chat.send("hello", by="admin")
        await until(lambda: chat.status == READY and "hello" in last_text(chat))
        assert chat.conversation is not None
        conversation_id = chat.conversation.id
        state.flush()
        state.store.path(conversation_id).unlink()  # as if its first write were still on its way
        assert [c.id for c in state.conversations("scripted").conversations] == [conversation_id]
        assert state.conversation_count("scripted") == 1
        assert state.conversations("other").conversations == []
        state.flush()
        state.delete_conversation(conversation_id)
        assert chat.conversation is not None  # the chat closes it in a moment
        assert state.conversations("scripted").conversations == []
    finally:
        await stop_all(state)
