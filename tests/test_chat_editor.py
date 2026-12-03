"""ChatEditor in a simulated page: sub-tabs by tier, the warning, a turn, a card, cancel, local only."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from nicegui import ui
from nicegui.testing import User
from nicegui.testing.user_simulation import user_simulation

from chat_support import FakeRoster, last_text, scripted_profile_toml, until
from editor_support import backends, make_context, make_state, open_editors, started, stop_all
from haybale_agents.chat.session import READY, RUNNING
from haybale_agents.chat.transcript import NoticeEntry
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.states.chat_state import ChatState
from haywire.api.workbench import AccessTier, OpenBehavior, SlotName, hui

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

PROFILE = scripted_profile_toml("scripted", "chat-test", sandboxed=True, label='"Scripted"')
TWO = scripted_profile_toml("viewer", "chat-view", sandboxed=True) + scripted_profile_toml(
    "admin", "chat-admin"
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
    return make_state(tmp_path, PROFILE, monkeypatch)


async def _open(
    user: User, state: ChatState, *, principal: str | None = "admin", local: bool = True
) -> ChatEditor:
    _, (editor,) = await open_editors(user, state, make_context(state, principal, local=local), ChatEditor)
    return editor


def test_identity_puts_it_in_aside_for_every_tier() -> None:
    identity = ChatEditor.class_identity
    assert identity.label == "Chat"
    assert identity.default_slot is SlotName.ASIDE
    assert identity.opens is OpenBehavior.REQUIRED
    assert identity.requires is AccessTier.VIEW


@pytest.mark.anyio
async def test_with_no_agent_running_it_says_who_starts_one(user: User, state: ChatState) -> None:
    await _open(user, state)
    await user.should_see("No agent is running")
    await user.should_see("Start one in the Agents editor.", retries=1)


@pytest.mark.anyio
async def test_with_authentication_off_the_header_tags_the_agent_admin_and_says_why(
    user: User, state: ChatState
) -> None:
    await started(state, "scripted")
    try:
        await _open(user, state, principal=None)
        await user.should_see("admin", marker="chat-tier")
        await user.should_see(
            content="Authentication is off: everyone sees this agent, and in the studio it acts as admin."
        )
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_with_authentication_on_the_header_tags_the_agent_with_its_principals_tier(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    state.profiles_path.write_text(TWO, encoding="utf-8")
    await started(state, "viewer")
    try:
        await _open(user, state, principal="ada")
        await user.should_see("view", marker="chat-tier")
        await user.should_see(content="In the studio it acts as its principal chat-view, with view.")
        await user.should_see("as chat-view", marker="chat-where")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_the_header_names_the_conversation_and_the_sub_tab_the_agent(
    user: User, state: ChatState
) -> None:
    chat = await started(state, "scripted")
    try:
        await _open(user, state)
        user.find(marker="chat-prompt").type("hello agent")
        user.find(marker="chat-send").click()
        await until(lambda: chat.status == READY and "hello agent" in last_text(chat))
        await user.should_see("hello agent", marker="chat-title")
        assert "Scripted" in _texts(user, "chat-tab-scripted")
        assert "Scripted" not in _texts(user, "chat-header")
        assert {"chat-menu", "chat-rename", "chat-copy"} <= _marks(user, "chat-header")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_an_admin_stops_and_starts_the_agent_from_the_header(user: User, state: ChatState) -> None:
    chat = await started(state, "scripted")
    try:
        await _open(user, state)
        assert "chat-stop" in _marks(user, "chat-header")
        assert "chat-stop" not in _marks(user, "chat-footer")
        user.find(marker="chat-stop").click()
        await until(lambda: not chat.alive)
        await chat.wait_idle()  # the stop has shut the process down and said so
        await user.should_see(marker="chat-restart")
        await user.should_not_see(marker="chat-stop")
        user.find(marker="chat-restart").click()
        await until(lambda: chat.status == READY)
        await user.should_see(marker="chat-stop")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_what_a_start_found_shows_above_the_prompt_until_dismissed_never_in_the_transcript(
    user: User, state: ChatState
) -> None:
    chat = await started(state, "scripted")
    try:
        await _open(user, state)
        await user.should_see("is ready, in", marker="chat-notes")
        assert not [e for e in chat.entries if isinstance(e, NoticeEntry)]  # the transcript stays clean
        user.find(marker="chat-notes-dismiss").click()
        await user.should_not_see(marker="chat-notes")
        user.find(marker="chat-stop").click()
        await until(lambda: not chat.alive)
        await chat.wait_idle()  # the stop has shut the process down and said so
        await user.should_see(marker="chat-restart")  # the footer redraws after the stop
        user.find(marker="chat-restart").click()
        await until(lambda: chat.status == READY)
        await user.should_see("is ready, in", marker="chat-notes")  # a new start, new notes
    finally:
        await stop_all(state)


def _within(user: User, marker: str) -> list[ui.element]:
    return [e for root in user.find(marker=marker).elements for e in root.descendants()]


def _texts(user: User, marker: str) -> list[str]:
    return [str(getattr(e, "text", "")) for e in _within(user, marker)]


def _marks(user: User, marker: str) -> set[str]:
    return {m for e in _within(user, marker) for m in e._markers}


@pytest.mark.anyio
async def test_send_shows_the_agents_answer(
    user: User, state: ChatState, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await started(state, "scripted")
    try:
        editor = await _open(user, state)
        user.find(marker="chat-prompt").type("hello agent")
        user.find(marker="chat-send").click()
        await until(lambda: chat.status == READY and "hello agent" in last_text(chat))
        await user.should_see(marker="chat-agent", content="hello agent")
        await user.should_see(marker="chat-user")
        await user.should_not_see("Ready")  # the usual state says nothing
        assert editor._prompt is not None and editor._prompt.value == ""
        copied: list[str] = []

        async def fake_copy(text: str) -> None:
            copied.append(text)

        monkeypatch.setattr(hui, "perform_copy", fake_copy)
        user.find(marker="chat-copy").click()
        await until(lambda: bool(copied))
        assert copied[0].startswith("# hello agent · chat with Scripted agent 1.0\n")
        assert "**admin:**\n\nhello agent" in copied[0]
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_a_permission_card_offers_the_agents_options_and_answers_with_the_click(
    user: User, state: ChatState
) -> None:
    chat = await started(state, "scripted")
    try:
        editor = await _open(user, state)
        chat.send("/permit", by="admin")
        await until(lambda: bool(chat.open_permissions()))
        await user.should_see("Write hello.txt")
        assert editor._tab_state(make_context(state, "admin")) == (1, True)
        user.find(marker="chat-option-yes").click()
        await until(lambda: chat.status == READY)
        await user.should_see("Answered: Allow once by admin")
        await user.should_see(marker="chat-agent", content="chose yes")
        assert editor._tab_state(make_context(state, "admin")) == (0, False)
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_cancel_stops_the_turn(user: User, state: ChatState) -> None:
    chat = await started(state, "scripted")
    try:
        await _open(user, state)
        chat.send("/slow")
        await until(lambda: chat.status == RUNNING)
        await user.should_see(marker="chat-cancel")
        user.find(marker="chat-cancel").click()
        await until(lambda: chat.status == READY)
        await user.should_see("Cancelled.")
        await user.should_not_see(marker="chat-cancel")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_two_agents_get_a_sub_tab_each_and_a_click_switches(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    state.profiles_path.write_text(TWO, encoding="utf-8")
    await started(state, "viewer")
    await started(state, "admin")
    try:
        editor = await _open(user, state, principal="ada")
        await user.should_see(marker="chat-tab-viewer")
        await user.should_see(marker="chat-tab-admin")
        assert editor._chat is not None and editor._chat.id == "viewer"
        user.find(marker="chat-tab-admin").click()
        await until(lambda: editor._chat is not None and editor._chat.id == "admin")
        await user.should_see("as chat-admin")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_a_user_sees_only_the_sub_tabs_their_tier_reaches_and_cannot_close_them(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    state.profiles_path.write_text(TWO, encoding="utf-8")
    await started(state, "viewer")
    await started(state, "admin")
    try:
        await _open(user, state, principal="vic")
        await user.should_see(marker="chat-tab-viewer")
        await user.should_not_see(marker="chat-tab-admin")
        await user.should_not_see(marker="chat-close-viewer")
        await user.should_not_see(marker="chat-stop")
        await user.should_see(marker="chat-prompt")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_a_demotion_takes_effect_at_the_next_redraw(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    state.profiles_path.write_text(TWO, encoding="utf-8")
    await started(state, "viewer")
    try:
        editor = await _open(user, state, principal="vic")
        await user.should_see(marker="chat-tab-viewer")
        roster.agents["chat-view"] = AccessTier.EDIT
        user.find(marker="chat-prompt").type("still there?")
        user.find(marker="chat-send").click()  # the action reads the roster again and redraws
        await user.should_see("No agent is running")
        assert editor._chat is None
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_a_chat_started_or_closed_elsewhere_shows_in_place(user: User, state: ChatState) -> None:
    await _open(user, state)
    await user.should_see("No agent is running")
    chat = await started(state, "scripted")
    try:
        await user.should_see(marker="chat-tab-scripted")
        state.close("scripted")
        await chat.wait_idle()
        await user.should_see("No agent is running")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_a_local_only_agent_takes_nothing_from_another_machine(user: User, state: ChatState) -> None:
    chat = await started(state, "scripted")
    try:
        await _open(user, state, local=False)
        await user.should_see(marker="chat-local-only")
        await user.should_not_see(marker="chat-prompt")
        chat.send("/permit", by="admin")
        await until(lambda: bool(chat.open_permissions()))
        await user.should_see("Write hello.txt")
        await user.should_not_see(marker="chat-option-yes")
        chat.cancel()
        await until(lambda: chat.status == READY)
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_an_agent_that_is_not_local_only_takes_prompts_from_anywhere(
    user: User, state: ChatState
) -> None:
    state.profiles_path.write_text(
        scripted_profile_toml("scripted", "chat-test", local_only="false"), encoding="utf-8"
    )
    await started(state, "scripted")
    try:
        await _open(user, state, local=False)
        await user.should_see(marker="chat-prompt")
        await user.should_not_see(marker="chat-local-only")
    finally:
        await stop_all(state)


async def _said(state: ChatState, text: str) -> str:
    """Start a conversation, say ``text``, close the chat; return the conversation's id."""
    chat = await started(state, "scripted")
    chat.send(text, by="admin")
    await until(lambda: chat.status == READY and text in last_text(chat))
    assert chat.conversation is not None
    conversation_id = chat.conversation.id
    state.close("scripted")
    await chat.wait_idle()
    return conversation_id


@pytest.mark.anyio
async def test_the_picker_lists_the_stored_conversations_and_continues_one(
    user: User, state: ChatState
) -> None:
    conversation_id = await _said(state, "first words")
    chat = state.open("scripted", by="admin")
    assert chat.conversation is None
    try:
        await _open(user, state)
        await user.should_see(marker="chat-picker")
        await user.should_see(marker="chat-restart")  # the header keeps its buttons while picking
        await user.should_see(marker="chat-history")
        await user.should_see(marker=f"chat-pick-{conversation_id}")
        await user.should_see("first words")
        await user.should_not_see(marker="chat-prompt")
        user.find(marker=f"chat-pick-{conversation_id}").click()
        await until(lambda: chat.status == READY)
        await user.should_see(marker="chat-title", content="first words")
        await user.should_see(marker="chat-user")
        await user.should_see(marker="chat-prompt")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_a_conversation_waiting_in_the_picker_is_hidden_from_non_admins(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    roster.agents["chat-test"] = roster.agents["chat-edit"]
    await _said(state, "first words")
    state.open("scripted", by="ada")
    await _open(user, state, principal="eve")
    await user.should_see("No agent is running")
    await user.should_not_see(marker="chat-picker")


@pytest.mark.anyio
async def test_an_admin_renames_the_conversation_in_the_header(user: User, state: ChatState) -> None:
    chat = await started(state, "scripted")
    try:
        chat.send("hello agent", by="admin")
        await until(lambda: chat.status == READY and "hello agent" in last_text(chat))
        await _open(user, state)
        await user.should_see(marker="chat-title", content="hello agent")
        user.find(marker="chat-rename").click()
        user.find(marker="chat-title-input").clear().type("My name")
        user.find(marker="chat-title-save").click()
        assert chat.conversation is not None
        await until(lambda: chat.conversation is not None and chat.conversation.title == "My name")
        await user.should_see(marker="chat-title", content="My name")
        stored = state.store.get(chat.conversation.id)
        assert stored is not None and stored.title == "My name"
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_a_non_admin_sees_the_title_but_no_rename_or_picker(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    roster.agents["chat-test"] = roster.agents["chat-edit"]
    chat = await started(state, "scripted")
    try:
        chat.send("hello agent", by="ada")
        await until(lambda: chat.status == READY and "hello agent" in last_text(chat))
        await _open(user, state, principal="eve")
        await user.should_see(marker="chat-title", content="hello agent")
        await user.should_not_see(marker="chat-rename")
        await user.should_not_see(marker="chat-history")
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_switching_while_a_turn_runs_asks_first(user: User, state: ChatState) -> None:
    chat = await started(state, "scripted")
    try:
        await _open(user, state)
        chat.send("/slow", by="admin")
        await until(lambda: last_text(chat) == "working")
        user.find(marker="chat-history").click()
        await user.should_see(marker="chat-picker")
        await user.should_see(marker="chat-stop")
        await user.should_see(marker="chat-history")
        user.find(marker="chat-pick-new").click()
        await user.should_see("A turn is running; it stops.")
        assert chat.status == RUNNING  # nothing happens before the answer
        user.find(kind=ui.button, content="Open").click()
        await until(
            lambda: chat.status == READY
            and chat.conversation is not None
            and not chat.conversation.said_anything
        )
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_the_picker_deletes_a_conversation_and_says_what_it_could_not_read(
    user: User, state: ChatState
) -> None:
    import json

    conversation_id = await _said(state, "to delete")
    folder = state.store.folder
    (folder / ("b" * 32 + ".json")).write_text("{broken", encoding="utf-8")
    newer = {"format": "haybale-agents.conversation", "version": 99, "agent": "scripted"}
    (folder / ("c" * 32 + ".json")).write_text(json.dumps(newer), encoding="utf-8")
    state.open("scripted", by="admin")
    try:
        editor = await _open(user, state)
        await user.should_see(marker="chat-pick-unreadable")
        await user.should_see(marker="chat-pick-newer", content="1 stored by a newer haybale-agents")
        user.find(marker=f"chat-pick-delete-{conversation_id}").click()
        await user.should_see("The conversation is gone for everyone who sees Scripted.")
        user.find(kind=ui.button, content="Delete").click()
        await until(lambda: not state.store.path(conversation_id).exists())
        await user.should_not_see(marker=f"chat-pick-{conversation_id}")
        assert editor._chat is not None
    finally:
        await stop_all(state)
