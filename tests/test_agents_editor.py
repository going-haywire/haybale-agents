"""AgentsEditor in a simulated page: rows, the dialog, the principal picker, start and stop."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from nicegui.testing import User
from nicegui.testing.user_simulation import user_simulation

from chat_support import FakeRoster, scripted_profile_toml, until
from editor_support import backends, make_context, make_state, open_editors, stop_all
from haybale_agents.chat.profiles import LOCKED, PROJECT_VOLUME, load_profiles
from haybale_agents.chat.session import READY, STOPPED
from haybale_agents.chat.signals import ShowChat
from haybale_agents.editors.agents_editor import AgentsEditor
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.states.chat_state import ChatState
from haybale_agents.states.chat_view import ChatView
from haywire.api.workbench import AccessTier, Reveal, SlotName

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

TWO = scripted_profile_toml("viewer", "chat-view", own_tools='"locked"') + scripted_profile_toml(
    "lost", "chat-missing"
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
    return make_state(tmp_path, TWO, monkeypatch)


def test_identity_puts_it_beside_the_volumes_editor_for_admins_only() -> None:
    identity = AgentsEditor.class_identity
    assert identity.label == "Agents"
    assert identity.default_slot is SlotName.ACTION
    assert identity.requires is AccessTier.ADMIN


@pytest.mark.anyio
async def test_rows_show_each_agents_tier_and_a_principal_missing_from_the_roster(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    await user.should_see(marker="agent-row-viewer")
    await user.should_see(marker="agent-tier-viewer", content="view")
    await user.should_see(marker="agent-problem-lost")
    await user.should_not_see(marker="agent-tier-lost")


@pytest.mark.anyio
async def test_a_broken_file_is_shown_and_offers_no_writes(user: User, state: ChatState) -> None:
    state.profiles_path.write_text("[agents.x]\nprincipal = 'p'\n", encoding="utf-8")
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    await user.should_see(marker="agents-file-error")
    await user.should_see("'command' must be a non-empty list of strings", retries=1)
    await user.should_not_see(marker="agent-add")


@pytest.mark.anyio
async def test_start_opens_the_chat_and_stop_ends_the_agent(user: User, state: ChatState) -> None:
    context = make_context(state, None)
    bus, (_agents, chat_editor) = await open_editors(user, state, context, AgentsEditor, ChatEditor)
    try:
        user.find(marker="agent-start-viewer").click()
        chat = state.chat("viewer")
        assert chat is not None
        await until(lambda: chat.status == READY)
        assert context.data[ChatView].selected == "viewer"
        assert Reveal(editor=ChatEditor) in bus.published
        assert ShowChat(chat_id="viewer") in bus.published
        await user.should_see(marker="chat-tab-viewer")
        await user.should_see(marker="agent-stop-viewer")
        user.find(marker="agent-stop-viewer").click()
        await until(lambda: chat.status == STOPPED)
        await user.should_see(marker="agent-start-viewer")
        assert chat_editor._chat is chat  # a stopped chat keeps its sub-tab
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_an_agent_whose_principal_is_missing_cannot_start(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    editor = (await open_editors(user, state, make_context(state, "ada"), AgentsEditor))[1][0]
    with user.client:  # the button is disabled; call what it would call
        editor._start("lost")
    await user.should_see("'chat-missing' is not in the roster")
    assert state.chat("lost") is None


@pytest.mark.anyio
async def test_the_dialog_adds_a_profile(user: User, state: ChatState, roster: FakeRoster) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    user.find(marker="agent-add").click()
    await user.should_see(marker="agent-dialog")
    user.find(marker="agent-dialog-name").type("goose")
    user.find(marker="agent-dialog-label").type("Goose")
    user.find(marker="agent-dialog-command").type("goose acp --with-builtin 'developer, memory'")
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-edit (edit)").click()
    user.find(marker="agent-dialog-env").type("GOOSE_PROVIDER, OLLAMA_HOST")
    user.find(marker="agent-dialog-volume").click()
    user.find(f"The project ({PROJECT_VOLUME})").click()
    user.find(marker="agent-dialog-own-tools").click()
    user.find("Locked: the harness's own tools are turned off").click()
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-row-goose")
    goose = next(p for p in load_profiles(state.profiles_path) if p.name == "goose")
    assert goose.label == "Goose"
    assert goose.command == ("goose", "acp", "--with-builtin", "developer, memory")
    assert goose.principal == "chat-edit"
    assert goose.env == ("GOOSE_PROVIDER", "OLLAMA_HOST")
    assert goose.volume == PROJECT_VOLUME
    assert goose.own_tools == LOCKED
    assert goose.local_only is True


@pytest.mark.anyio
async def test_the_dialog_refuses_a_wrong_profile_and_says_why(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    user.find(marker="agent-add").click()
    user.find(marker="agent-dialog-name").type("viewer")
    user.find(marker="agent-dialog-command").type("x")
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-view (view)").click()
    user.find(marker="agent-dialog-save").click()
    await user.should_see("exists already")


@pytest.mark.anyio
async def test_editing_keeps_a_principal_that_left_the_roster_visible(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    user.find(marker="agent-edit-lost").click()
    await user.should_see(marker="agent-dialog")
    await user.should_see("chat-missing (not in the roster)")


@pytest.mark.anyio
async def test_with_no_agent_principal_the_picker_says_where_to_make_one(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    roster.agents.clear()
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    user.find(marker="agent-add").click()
    await user.should_see(marker="agent-dialog-no-principal")


@pytest.mark.anyio
async def test_with_authentication_off_the_principal_is_typed(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-viewer").click()
    await user.should_see(marker="agent-dialog-auth-off")
    user.find(marker="agent-dialog-principal").clear().type("chat-other")
    user.find(marker="agent-dialog-local-only").click()
    user.find(marker="agent-dialog-save").click()
    await until(lambda: load_profiles(state.profiles_path)[0].principal == "chat-other")
    viewer = load_profiles(state.profiles_path)[0]
    assert viewer.local_only is False
    assert viewer.own_tools == LOCKED  # unchanged fields stay


@pytest.mark.anyio
async def test_deleting_a_profile_closes_its_chat(user: User, state: ChatState) -> None:
    editor = (await open_editors(user, state, make_context(state, None), AgentsEditor))[1][0]
    try:
        with user.client:
            editor._start("viewer")
        chat = state.chat("viewer")
        assert chat is not None
        await until(lambda: chat.status == READY)
        state.delete_profile("viewer")
        assert state.chat("viewer") is None
        await chat.wait_idle()
        await user.should_not_see(marker="agent-row-viewer")
    finally:
        await stop_all(state)
