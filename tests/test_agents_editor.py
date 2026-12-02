"""AgentsEditor in a simulated page: rows, the dialog, the principal picker, start and stop."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import replace
from pathlib import Path

import pytest
from nicegui import ui
from nicegui.testing import User
from nicegui.testing.user_simulation import user_simulation

from chat_support import FakeRoster, process_gone, scripted_profile, scripted_profile_toml, until
from editor_support import backends, make_context, make_state, open_editors, stop_all
from harness_support import Bin, fake_bin
from haybale_agents.chat.profiles import (
    LOCAL_MODEL,
    LOCKED,
    OPEN,
    PROJECT_VOLUME,
    PROVIDER_MODEL,
    load_profiles,
    own_folder,
)
from haybale_agents.chat.session import READY, STOPPED
from haybale_agents.chat.signals import ShowChat
from haybale_agents.chat.volumes import folder_volume, make_folder_volume
from haybale_agents.chat.access import tier_text
from haybale_agents.editors.agents_editor import AgentsEditor
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.states.chat_state import ChatState
from haybale_agents.states.chat_view import ChatView
from haywire.api import list_volumes
from haywire.api.workbench import AccessTier, AgentPrincipal, Reveal, SlotName
from haywire.core.volumes.store import get_volume_store
from haywire.ui.components.popup.popup import Popup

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
    user.find(f"Project ({PROJECT_VOLUME})").click()
    await user.should_see("Haywire adds no lock there", marker="agent-dialog-rights")
    await user.should_not_see(marker="agent-dialog-lock")  # in another volume the folder decides
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-row-goose")
    goose = next(p for p in load_profiles(state.profiles_path) if p.name == "goose")
    assert goose.label == "Goose"
    assert goose.command == ("goose", "acp", "--with-builtin", "developer, memory")
    assert goose.principal == "chat-edit"
    assert goose.env == ("GOOSE_PROVIDER", "OLLAMA_HOST")
    assert goose.volume_key == PROJECT_VOLUME
    assert goose.own_tools == OPEN and goose.recipe is None
    assert goose.local_only is True
    await user.should_see("tools from folder", marker="agent-tools-goose")
    await user.should_see("model default", marker="agent-model-goose")


@pytest.mark.anyio
async def test_the_dialog_locks_an_agent_in_its_own_folder_with_a_recipe(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    user.find(marker="agent-add").click()
    user.find(marker="agent-dialog-name").type("oc")
    user.find(marker="agent-dialog-command").type("opencode acp")
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-view (view)").click()
    await user.should_see("tools stay on", marker="agent-dialog-rights")  # no recipe: open by default
    user.find(marker="agent-dialog-recipe").click()
    user.find("OpenCode").click()
    await user.should_see("Haywire's recipe turns off every built-in tool", marker="agent-dialog-rights")
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-row-oc")
    oc = next(p for p in load_profiles(state.profiles_path) if p.name == "oc")
    assert oc.recipe == "opencode" and oc.own_tools == LOCKED and oc.uses_own_folder
    await user.should_see("tools locked", marker="agent-tools-oc")
    await user.should_see(marker="agent-tier-oc", content="view")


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
async def test_the_dialog_says_who_may_write_to_the_agent(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-viewer").click()
    await user.should_see("Only for local users")
    await user.should_see("Only a browser on the studio's machine", marker="agent-dialog-local-text")
    user.find(marker="agent-dialog-local-only").click()
    await user.should_see("Everyone who sees the agent", marker="agent-dialog-local-text")


@pytest.mark.anyio
async def test_editing_keeps_the_model_chosen_in_the_chat_while_the_command_stays(
    user: User, state: ChatState
) -> None:
    viewer = state.profile("viewer")
    assert viewer is not None
    state.save_profile(replace(viewer, model="large"))
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-viewer").click()
    user.find(marker="agent-dialog-local-only").click()
    user.find(marker="agent-dialog-save").click()
    await until(lambda: load_profiles(state.profiles_path)[0].local_only is False)
    assert load_profiles(state.profiles_path)[0].model == "large"

    user.find(marker="agent-edit-viewer").click()
    user.find(marker="agent-dialog-command").clear().type("other-agent acp")
    user.find(marker="agent-dialog-save").click()
    await until(lambda: load_profiles(state.profiles_path)[0].command == ("other-agent", "acp"))
    assert load_profiles(state.profiles_path)[0].model is None  # another harness, its own models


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


# -- Find agents -----------------------------------------------------------------


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bin:
    """Fake harnesses on a PATH of their own: the search never meets a real CLI."""
    return fake_bin(tmp_path, monkeypatch)


@pytest.mark.anyio
async def test_find_agents_shows_each_harness_and_uses_one_for_a_new_profile(
    user: User, state: ChatState, fake: Bin
) -> None:
    fake.add(
        "opencode",
        '[ "$1" = --version ] && echo "opencode v2.4.2"\n'
        '[ "$1" = auth ] && echo "No authenticated integrations"\nexit 0',
    )
    fake.add("codex", '[ "$1" = login ] && { echo "Not logged in"; exit 1; }\necho "codex-cli 0.172.0"')
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-find").click()
    await user.should_see(marker="find-dialog")
    await user.should_see(marker="find-use-opencode")
    await user.should_see(marker="find-name-opencode", content="OpenCode")
    await user.should_see("opencode v2.4.2 · not signed in (no provider login)")
    await user.should_see("model on a provider's servers: OpenCode Zen (OpenCode's hosted models)")
    await user.should_see(marker="find-problem-codex")  # its ACP adapter is missing
    await user.should_not_see(marker="find-use-codex")
    await user.should_see(marker="find-state-goose", content="not installed")
    user.find(marker="find-use-opencode").click()
    await user.should_see(marker="agent-dialog")
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-row-opencode")
    opencode = next(p for p in load_profiles(state.profiles_path) if p.name == "opencode")
    assert opencode.command == ("opencode", "acp")
    assert opencode.principal == "chat-opencode"
    assert opencode.model_runs == PROVIDER_MODEL
    assert opencode.model_by == "OpenCode Zen (OpenCode's hosted models)"
    await user.should_see(marker="agent-model-opencode")
    assert sorted(fake.ran()) == [
        "codex --version",
        "codex login status",
        "opencode --version",
        "opencode auth list",
    ]


@pytest.mark.anyio
async def test_using_a_harness_twice_gives_the_second_profile_a_free_name(
    user: User, state: ChatState, fake: Bin
) -> None:
    fake.add("kimi", "echo 2.8.1")
    state.save_profile(scripted_profile(name="kimi", label="Kimi", principal="chat-kimi", env=()), new=True)
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-find").click()
    await user.should_see(marker="find-use-kimi")
    user.find(marker="find-use-kimi").click()
    await user.should_see(marker="agent-dialog")
    user.find(marker="agent-dialog-save").click()
    await until(lambda: any(p.name == "kimi-2" for p in load_profiles(state.profiles_path)))
    second = next(p for p in load_profiles(state.profiles_path) if p.name == "kimi-2")
    assert second.command == ("kimi", "acp")
    assert second.model_by == "Moonshot AI"


@pytest.mark.anyio
async def test_closing_find_agents_stops_the_search(
    user: User, state: ChatState, fake: Bin, tmp_path: Path
) -> None:
    pidfile = tmp_path / "child.pid"
    fake.add("goose", f'sleep 30 &\necho $! > "{pidfile}"\nwait')
    editor = (await open_editors(user, state, make_context(state, None), AgentsEditor))[1][0]
    user.find(marker="agent-find").click()
    await until(pidfile.exists, timeout=10)
    user.find(marker="find-close").click()
    pid = int(pidfile.read_text())
    await until(lambda: process_gone(pid), timeout=10)
    assert editor._search is None


@pytest.mark.anyio
async def test_the_dialog_sets_where_the_model_runs(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-viewer").click()
    await user.should_see(marker="agent-dialog-model-runs")
    user.find(marker="agent-dialog-model-runs").click()
    user.find("This machine").click()
    user.find(marker="agent-dialog-model-by").type("Ollama (localhost:11434)")
    user.find(marker="agent-dialog-save").click()
    await until(lambda: load_profiles(state.profiles_path)[0].model_runs == LOCAL_MODEL)
    assert load_profiles(state.profiles_path)[0].model_by == "Ollama (localhost:11434)"
    await user.should_see("model on this machine: Ollama (localhost:11434)")


@pytest.mark.anyio
async def test_delete_closes_the_dialog_before_it_asks(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-viewer").click()
    await user.should_see(marker="agent-dialog")
    (dialog,) = user.find(marker="agent-dialog").elements
    assert dialog.value is True
    user.find(marker="agent-dialog-delete").click()
    await user.should_see("Its chat closes for everyone")
    assert dialog.is_deleted  # so the confirmation is not hidden beneath it
    user.find(kind=ui.button, content="Delete").click()
    await until(lambda: [p.name for p in load_profiles(state.profiles_path)] == ["lost"])
    assert not any(popup.is_open for popup in user.find(kind=Popup).elements)
    await user.should_not_see(marker="agent-row-viewer")


@pytest.mark.anyio
async def test_deleting_an_agent_says_how_many_conversations_go_with_it(
    user: User, state: ChatState
) -> None:
    from editor_support import started

    chat = await started(state, "viewer")
    chat.send("remember this", by="admin")
    await until(
        lambda: chat.status == READY
        and "remember this" in "".join(getattr(e, "text", "") for e in chat.entries[-1:])
    )
    state.close("viewer")
    await chat.wait_idle()
    assert state.conversation_count("viewer") == 1
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-viewer").click()
    user.find(marker="agent-dialog-delete").click()
    await user.should_see("Its 1 stored conversation is deleted too, in every project", retries=3)
    user.find(kind=ui.button, content="Delete agent and 1 conversation").click()
    await until(lambda: state.conversation_count("viewer") == 0)
    await user.should_not_see(marker="agent-row-viewer")


@pytest.mark.anyio
async def test_start_shows_the_picker_when_the_agent_has_stored_conversations(
    user: User, state: ChatState
) -> None:
    from editor_support import started

    chat = await started(state, "viewer")
    chat.send("earlier", by="admin")
    await until(
        lambda: chat.status == READY and chat.conversation is not None and chat.conversation.said_anything
    )
    await until(lambda: "earlier" in "".join(getattr(e, "text", "") for e in chat.entries))
    state.close("viewer")
    await chat.wait_idle()
    try:
        await open_editors(user, state, make_context(state, None), AgentsEditor, ChatEditor)
        user.find(marker="agent-start-viewer").click()
        opened = state.chat("viewer")
        assert opened is not None and opened.conversation is None and opened._proc is None
        await user.should_see(marker="chat-picker")
    finally:
        await stop_all(state)


# -- the row: two lines, a menu, the running edge, and the agent's folder as a volume ---------


def _element(user: User, marker: str) -> ui.element:
    return next(iter(user.find(marker=marker).elements))


@pytest.mark.anyio
async def test_a_row_shows_its_model_and_tools_and_explains_the_rest_in_tooltips(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    await user.should_see("model default", marker="agent-model-viewer")
    await user.should_see("tools locked, not enforced", marker="agent-tools-viewer")  # no recipe
    await user.should_see("tools open", marker="agent-tools-admin")
    await user.should_not_see("as chat-view")  # the command and principal are the name's tooltip
    await user.should_see(content="as the principal chat-view")
    await user.should_see(
        content="The tier the agent acts with in the studio: that of its principal chat-view."
    )


def test_the_tier_tooltip_says_where_the_tier_comes_from() -> None:
    profile = scripted_profile(principal="p")
    assert "Authentication is off" in tier_text(profile, AccessTier.ADMIN, None)
    roster = [AgentPrincipal(name="p", tier=AccessTier.VIEW)]
    assert tier_text(profile, AccessTier.EDIT, roster) == (
        "The tier the agent acts with in the studio: that of its principal p (view), "
        "raised to edit while its own tools are open."
    )


@pytest.mark.anyio
async def test_a_running_agents_row_is_marked_at_its_left_edge(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    try:
        assert "box-shadow" not in _element(user, "agent-row-viewer")._style
        user.find(marker="agent-start-viewer").click()
        chat = state.chat("viewer")
        assert chat is not None
        await until(lambda: chat.status == READY)
        await user.should_see(marker="agent-stop-viewer")
        assert "var(--hw-success)" in _element(user, "agent-row-viewer")._style["box-shadow"]
        assert not [e for e in user.find(content="running").elements if getattr(e, "text", "") == "running"]
    finally:
        await stop_all(state)


@pytest.mark.anyio
async def test_the_menu_makes_the_agents_folder_a_user_volume_it_never_removes(
    user: User, state: ChatState, chat_home: Path
) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-menu-viewer").click()
    user.find(marker="agent-make-volume-viewer").click()
    folder = own_folder("viewer")
    volume = next(v for v in list_volumes() if v.key == "user:volume:agent-viewer")
    assert volume.location == folder and folder.is_dir()
    await user.should_see(marker="agent-volume-viewer")  # the menu now names it
    get_volume_store().remove("user:volume:agent-viewer")  # the user deletes it in the Volumes editor
    _menu(user, "agent-menu-viewer").open()  # no signal says so: the menu asks when it opens
    await user.should_see(marker="agent-make-volume-viewer")
    await user.should_not_see(marker="agent-volume-viewer")
    state.delete_profile("viewer")
    assert folder.is_dir()  # deleting the agent leaves its folder
    assert not [v for v in list_volumes() if v.key == "user:volume:agent-viewer"]


@pytest.mark.anyio
async def test_a_menu_closes_after_its_command(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    menu = _menu(user, "agent-menu-viewer")
    menu.open()
    user.find(marker="agent-edit-viewer").click()
    await user.should_see(marker="agent-dialog")
    assert menu.value is False


def _menu(user: User, mark: str) -> ui.menu:
    """Return the menu of the ☰ button marked ``mark``."""
    return next(e for e in _element(user, mark).descendants() if isinstance(e, ui.menu))


def test_a_folder_volume_is_found_by_its_location_and_never_made_twice(chat_home: Path) -> None:
    profile = scripted_profile(name="viewer")
    assert folder_volume(profile) is None
    assert make_folder_volume(profile) == "user:volume:agent-viewer"
    found = folder_volume(profile)
    assert found is not None and found.key == "user:volume:agent-viewer"
    with pytest.raises(ValueError, match="exists already"):
        make_folder_volume(profile)
    get_volume_store().update("user:volume:agent-viewer", location=chat_home / "elsewhere")
    assert folder_volume(profile) is None  # moved away: no longer the agent's folder
