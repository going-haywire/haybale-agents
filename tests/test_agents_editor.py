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
from haybale_agents.chat.harnesses import HARNESSES
from haybale_agents.chat.profiles import PROJECT_VOLUME, load_profiles, own_folder
from haybale_agents.chat.recipes import OPEN, SANDBOXED, mode_text, mode_words
from haybale_agents.chat.session import READY, STOPPED
from haybale_agents.chat.signals import ShowChat
from haybale_agents.chat.volumes import folder_volume
from haybale_agents.chat.access import read_principals, tier_text
from haybale_agents.editors.agents_editor import (
    ANYONE,
    CHAT_CHOICES,
    INSTALL_PAGE,
    OPEN_TEXT,
    OTHER_PAGE,
    SANDBOXED_TEXT,
    AgentsEditor,
    guide_headings,
    heading_id,
    local_text,
)
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.states.chat_state import ChatState
from haybale_agents.states.chat_view import ChatView
from haywire.api import list_volumes
from haywire.api.workbench import (
    AccessTier,
    AgentPrincipal,
    Reveal,
    RevealAddVolume,
    SlotName,
    VolumesChanged,
)
from haywire.core.volumes.store import get_volume_store
from haywire.ui.components.popup.popup import Popup

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

TWO = scripted_profile_toml("viewer", "chat-view", sandboxed=True) + scripted_profile_toml(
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
    await user.should_see("[agents.x]", retries=1)  # the table at fault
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
async def test_an_open_agent_with_too_low_a_principal_points_to_edit(
    user: User, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, roster: FakeRoster
) -> None:
    state = make_state(tmp_path, scripted_profile_toml("low", "chat-edit"), monkeypatch)
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    await user.should_see(
        marker="agent-problem-low", content=["chat-edit", "admin"]
    )  # who, and the tier it needs
    await user.should_not_see(marker="agent-problem-guide-low")  # no principal to create
    user.find(marker="agent-problem-edit-low").click()
    await user.should_see(marker="agent-dialog-label", content="Low")  # Low's settings


@pytest.mark.anyio
async def test_an_agent_whose_principal_is_missing_cannot_start(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    editor = (await open_editors(user, state, make_context(state, "ada"), AgentsEditor))[1][0]
    with user.client:  # the button is disabled; call what it would call
        editor._start("lost")
    await user.should_see(marker="agent-problem-lost", content="chat-missing")
    assert state.chat("lost") is None


def _set(user: User, marker: str, value: object) -> None:
    """Set the value of the element marked ``marker`` (a ``ui.toggle``, which the simulation cannot click)."""
    with user.client:
        next(iter(user.find(marker=marker).elements)).value = value


@pytest.mark.anyio
async def test_the_dialog_adds_another_program_which_is_open_only(
    user: User, state: ChatState, roster: FakeRoster, fake: Bin
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    user.find(marker="agent-add").click()
    await user.should_see(marker="agent-dialog")
    user.find(marker="program-pick-other").click()
    await user.should_see(marker="agent-dialog-command")
    await user.should_see(marker="agent-dialog-other")
    await user.should_see(marker="agent-dialog-other-guide")
    await user.should_not_see(marker="agent-dialog-mode")  # no Sandboxed for another program
    user.find(marker="agent-dialog-name").type("gemini")
    user.find(marker="agent-dialog-label").type("Gemini")
    user.find(marker="agent-dialog-command").type("gemini --acp --model 'flash, fast'")
    user.find(marker="agent-dialog-env").type("GEMINI_API_KEY, GOOGLE_API_KEY")
    await user.should_see(OPEN_TEXT, marker="agent-dialog-rights")
    user.find(marker="agent-dialog-volume").click()
    user.find(f"Project ({PROJECT_VOLUME})").click()
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-edit (edit)").click()
    await user.should_see(marker="agent-dialog-needs-admin", content=["chat-edit", "admin"])
    await user.should_not_see(
        marker="agent-dialog-needs-admin", content="Sandboxed"
    )  # no recipe: no way out
    assert not _element(user, "agent-dialog-save").enabled  # Add waits for an admin principal
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-admin (admin)").click()
    await user.should_not_see(marker="agent-dialog-needs-admin")
    assert _element(user, "agent-dialog-save").enabled
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-row-gemini")
    gemini = next(p for p in load_profiles(state.profiles_path) if p.name == "gemini")
    assert gemini.label == "Gemini"
    assert gemini.program is None and not gemini.sandboxed
    assert gemini.command == ("gemini", "--acp", "--model", "flash, fast")
    assert gemini.principal == "chat-admin"
    assert gemini.env == ("GEMINI_API_KEY", "GOOGLE_API_KEY")
    assert gemini.volume_key == PROJECT_VOLUME
    assert gemini.local_only is True
    await user.should_see(marker="agent-mode-gemini", content=mode_words(gemini))
    await user.should_see(marker="agent-model-gemini", content="default")


@pytest.mark.anyio
async def test_another_program_needs_its_command(
    user: User, state: ChatState, roster: FakeRoster, fake: Bin
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    user.find(marker="agent-add").click()
    user.find(marker="program-pick-other").click()
    user.find(marker="agent-dialog-name").type("x")
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-admin (admin)").click()
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-dialog-error")
    assert not [p for p in load_profiles(state.profiles_path) if p.name == "x"]


async def _pick_opencode(user: User, fake: Bin) -> None:
    fake.add("opencode", '[ "$1" = --version ] && echo "2.4.3"\nexit 0')
    user.find(marker="agent-add").click()
    await user.should_see(marker="program-pick-opencode", retries=50)
    user.find(marker="program-pick-opencode").click()
    await user.should_see(marker="agent-dialog-mode")


@pytest.mark.anyio
async def test_a_program_is_added_sandboxed_by_default(
    user: User, state: ChatState, roster: FakeRoster, fake: Bin
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    await _pick_opencode(user, fake)
    await user.should_see(marker="agent-dialog-name", content="opencode")  # the name it proposes
    await user.should_see(marker="agent-dialog-program")
    await user.should_see(content=["OpenCode", "opencode acp"])  # the program and its command
    assert next(iter(user.find(marker="agent-dialog-mode").elements)).value == SANDBOXED
    await user.should_see(SANDBOXED_TEXT, marker="agent-dialog-rights")
    await user.should_see(marker="agent-dialog-principal")
    await user.should_not_see(marker="agent-dialog-volume")  # a sandboxed agent starts in its own folder
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-view (view)").click()
    await user.should_not_see(marker="agent-dialog-needs-admin")  # sandboxed: any principal
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-row-opencode")
    opencode = next(p for p in load_profiles(state.profiles_path) if p.name == "opencode")
    assert opencode.program == "opencode" and opencode.sandboxed and opencode.uses_own_folder
    assert opencode.command == () and opencode.argv == ("opencode", "acp")
    assert opencode.label == "OpenCode"
    await user.should_see(marker="agent-mode-opencode", content=SANDBOXED)
    await user.should_see(marker="agent-tier-opencode", content="view")


@pytest.mark.anyio
async def test_an_open_program_may_start_in_the_project_and_needs_an_admin_principal(
    user: User, state: ChatState, roster: FakeRoster, fake: Bin
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    await _pick_opencode(user, fake)
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-view (view)").click()
    assert _element(user, "agent-dialog-save").enabled  # sandboxed, the view principal will do
    _set(user, "agent-dialog-mode", OPEN)
    await user.should_see(marker="agent-dialog-volume")
    await user.should_see(OPEN_TEXT, marker="agent-dialog-rights")
    await user.should_see(marker="agent-dialog-needs-admin", content=["chat-view", "admin", "Sandboxed"])
    assert not _element(user, "agent-dialog-save").enabled
    user.find(marker="agent-dialog-volume").click()
    user.find(f"Project ({PROJECT_VOLUME})").click()
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-admin (admin)").click()
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-row-opencode")
    opencode = next(p for p in load_profiles(state.profiles_path) if p.name == "opencode")
    assert opencode.program == "opencode" and not opencode.sandboxed
    assert opencode.volume_key == PROJECT_VOLUME
    await user.should_see(marker="agent-mode-opencode", content=mode_words(opencode))
    await user.should_see(marker="agent-tier-opencode", content="admin")


@pytest.mark.anyio
async def test_back_to_sandboxed_the_starting_folder_is_its_own_again(
    user: User, state: ChatState, roster: FakeRoster, fake: Bin
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    await _pick_opencode(user, fake)
    _set(user, "agent-dialog-mode", OPEN)
    user.find(marker="agent-dialog-volume").click()
    user.find(f"Project ({PROJECT_VOLUME})").click()
    _set(user, "agent-dialog-mode", SANDBOXED)
    await user.should_not_see(marker="agent-dialog-volume")
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-view (view)").click()
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-row-opencode")
    opencode = next(p for p in load_profiles(state.profiles_path) if p.name == "opencode")
    assert opencode.sandboxed and opencode.volume_key is None


@pytest.mark.anyio
async def test_the_dialog_refuses_a_wrong_profile_and_says_why(
    user: User, state: ChatState, roster: FakeRoster, fake: Bin
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    user.find(marker="agent-add").click()
    user.find(marker="program-pick-other").click()
    user.find(marker="agent-dialog-name").type("viewer")
    user.find(marker="agent-dialog-command").type("x")
    user.find(marker="agent-dialog-principal").click()
    user.find("chat-admin (admin)").click()
    user.find(marker="agent-dialog-save").click()
    await user.should_see(marker="agent-dialog-error", content="viewer")  # the name that is taken
    assert [p.name for p in load_profiles(state.profiles_path)] == ["viewer", "lost"]


@pytest.mark.anyio
async def test_edit_opens_straight_on_the_settings(user: User, state: ChatState, fake: Bin) -> None:
    editor = (await open_editors(user, state, make_context(state, None), AgentsEditor))[1][0]
    user.find(marker="agent-edit-viewer").click()
    await user.should_see(marker="agent-dialog-mode")
    await user.should_see(marker="agent-dialog-label", content="Viewer")  # Viewer's settings
    await user.should_not_see(marker="program-pick-other")
    await user.should_not_see(marker="agent-dialog-back")
    assert editor._search is None  # nothing is searched for
    assert fake.ran() == []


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
    user: User, state: ChatState, roster: FakeRoster, fake: Bin
) -> None:
    roster.agents.clear()
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    user.find(marker="agent-add").click()
    user.find(marker="program-pick-other").click()
    await user.should_see(marker="agent-dialog-no-principal")


@pytest.mark.anyio
async def test_with_authentication_off_the_principal_is_typed(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-viewer").click()
    await user.should_see(marker="agent-dialog-auth-off")
    user.find(marker="agent-dialog-principal").clear().type("chat-other")
    user.find(marker="agent-dialog-local-only").click()
    user.find(CHAT_CHOICES[ANYONE]).click()
    user.find(marker="agent-dialog-save").click()
    await until(lambda: load_profiles(state.profiles_path)[0].principal == "chat-other")
    viewer = load_profiles(state.profiles_path)[0]
    assert viewer.local_only is False
    assert viewer.sandboxed and viewer.program == "scripted"  # unchanged fields stay


@pytest.mark.anyio
async def test_the_dialog_says_who_may_chat_with_the_agent(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-viewer").click()
    await user.should_see(marker="agent-dialog-local-only")
    await user.should_see(marker="agent-dialog-local-text", content=local_text(True))
    user.find(marker="agent-dialog-local-only").click()
    user.find(CHAT_CHOICES[ANYONE]).click()
    await user.should_see(marker="agent-dialog-local-text", content=local_text(False))


@pytest.mark.anyio
async def test_editing_keeps_the_model_chosen_in_the_chat_while_the_program_stays(
    user: User, state: ChatState
) -> None:
    lost = state.profile("lost")
    assert lost is not None
    state.save_profile(replace(lost, model="large"))
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-lost").click()
    user.find(marker="agent-dialog-local-only").click()
    user.find(CHAT_CHOICES[ANYONE]).click()
    user.find(marker="agent-dialog-save").click()
    await until(lambda: load_profiles(state.profiles_path)[1].local_only is False)
    assert load_profiles(state.profiles_path)[1].model == "large"

    user.find(marker="agent-edit-lost").click()
    user.find(marker="agent-dialog-command").clear().type("other-agent acp")
    user.find(marker="agent-dialog-save").click()
    await until(lambda: load_profiles(state.profiles_path)[1].command == ("other-agent", "acp"))
    assert load_profiles(state.profiles_path)[1].model is None  # another program, its own models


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


def test_the_guide_has_an_install_section_for_each_program_and_a_page_for_the_others() -> None:
    assert {heading_id(harness.label) for harness in HARNESSES} <= guide_headings(INSTALL_PAGE)
    assert heading_id("Gemini CLI") not in guide_headings(INSTALL_PAGE)
    assert heading_id("Gemini CLI") in guide_headings(OTHER_PAGE) or "gemini --acp" in _page_text(OTHER_PAGE)
    assert guide_headings("no-such-page") == set()


def _page_text(slug: str) -> str:
    from haybale_agents.editors.guide_editor import guide_pages

    return next(p for p in guide_pages() if p.slug == slug).path.read_text(encoding="utf-8")


@pytest.mark.anyio
async def test_the_add_dialog_opens_on_the_programs_with_the_search_running(
    user: User, state: ChatState, fake: Bin
) -> None:
    fake.add(
        "opencode",
        '[ "$1" = --version ] && echo "opencode v2.4.2"\n'
        '[ "$1" = auth ] && echo "No authenticated integrations"\nexit 0',
    )
    fake.add("codex", '[ "$1" = login ] && { echo "Not logged in"; exit 1; }\necho "codex-cli 0.172.0"')
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    await user.should_not_see(marker="agent-find")  # no separate Find agents
    user.find(marker="agent-add").click()
    await user.should_see(marker="agent-dialog")
    await user.should_see(marker="programs-commands")
    await user.should_see(marker="program-pick-opencode", retries=50)
    await user.should_see(marker="program-name-opencode", content="OpenCode")
    await user.should_see(marker="program-summary-opencode", content="opencode v2.4.2", retries=50)
    await user.should_see(marker="program-problem-codex", retries=50)  # its ACP adapter is missing
    await user.should_not_see(marker="program-pick-codex")
    await user.should_see(marker="program-state-codex", content="not ready")  # installed, but cannot start
    await user.should_not_see(marker="program-unchecked-codex")  # no adapter version: nothing to compare
    await user.should_see(retries=50, marker="program-state-goose", content="not installed")
    await user.should_see(marker="program-guide-goose")  # the guide says how to install goose
    await user.should_see(marker="program-pick-other")
    await user.should_see(marker="programs-commands", content=["opencode --version", "opencode auth list"])
    await until(lambda: len(fake.ran()) == 4)
    assert sorted(fake.ran()) == [
        "codex --version",
        "codex login status",
        "opencode --version",
        "opencode auth list",
    ]
    user.find(marker="programs-again").click()  # Check again runs the same commands
    await until(lambda: len(fake.ran()) == 8)


@pytest.mark.anyio
async def test_a_version_the_recipe_was_not_checked_with_is_said(
    user: User, state: ChatState, fake: Bin
) -> None:
    fake.add("goose", "echo 1.62.0")
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-add").click()
    await user.should_see(marker="program-summary-goose", content="1.62.0", retries=50)
    await user.should_see(
        marker="program-unchecked-goose", content="1.61"
    )  # the version it was checked with
    await user.should_see(marker="program-pick-goose", retries=50)  # it can still be added


@pytest.mark.anyio
async def test_using_a_program_twice_gives_the_second_agent_a_free_name(
    user: User, state: ChatState, fake: Bin
) -> None:
    fake.add("goose", "echo 1.61.1")
    state.save_profile(
        scripted_profile(name="goose", label="Goose", principal="chat-goose", env=()), new=True
    )
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-add").click()
    await user.should_see(marker="program-pick-goose", retries=50)
    user.find(marker="program-pick-goose").click()
    await user.should_see(marker="agent-dialog-mode")
    user.find(marker="agent-dialog-save").click()
    await until(lambda: any(p.name == "goose-2" for p in load_profiles(state.profiles_path)))
    second = next(p for p in load_profiles(state.profiles_path) if p.name == "goose-2")
    assert second.program == "goose" and second.sandboxed and second.principal == "chat-goose-2"


@pytest.mark.anyio
async def test_back_returns_to_the_programs(user: User, state: ChatState, fake: Bin) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-add").click()
    user.find(marker="program-pick-other").click()
    await user.should_see(marker="agent-dialog-command")
    user.find(marker="agent-dialog-back").click()
    await user.should_see(marker="program-pick-other")
    await user.should_not_see(marker="agent-dialog-command")


@pytest.mark.anyio
async def test_closing_the_dialog_stops_the_search(
    user: User, state: ChatState, fake: Bin, tmp_path: Path
) -> None:
    pidfile = tmp_path / "child.pid"
    fake.add("goose", f'sleep 30 &\necho $! > "{pidfile}"\nwait')
    editor = (await open_editors(user, state, make_context(state, None), AgentsEditor))[1][0]
    user.find(marker="agent-add").click()
    await until(pidfile.exists, timeout=10)
    user.find(marker="agent-dialog-cancel").click()
    pid = int(pidfile.read_text())
    await until(lambda: process_gone(pid), timeout=10)
    assert editor._search is None


@pytest.mark.anyio
async def test_delete_is_in_the_rows_menu_and_asks_first(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="agent-edit-viewer").click()
    await user.should_see(marker="agent-dialog")
    await user.should_not_see(marker="agent-dialog-delete")  # the dialog deletes nothing
    user.find(marker="agent-dialog-cancel").click()
    user.find(marker="agent-delete-viewer").click()
    await user.should_see(kind=ui.button, content="Delete")  # it asks first
    assert [p.name for p in load_profiles(state.profiles_path)] == ["viewer", "lost"]  # not yet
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
    user.find(marker="agent-delete-viewer").click()
    await user.should_see(kind=ui.button, content=["Delete", "1 conversation"], retries=3)  # the count
    user.find(kind=ui.button, content=["Delete", "1 conversation"]).click()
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
async def test_a_row_shows_its_model_and_sandboxed_or_open_and_explains_the_rest_in_tooltips(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    await open_editors(user, state, make_context(state, "ada"), AgentsEditor)
    viewer, lost = state.profile("viewer"), state.profile("lost")
    assert viewer is not None and lost is not None
    await user.should_see(marker="agent-model-viewer", content="default")
    await user.should_see(marker="agent-mode-viewer", content=SANDBOXED)
    await user.should_see(marker="agent-mode-lost", content=OPEN)
    await user.should_see(kind=ui.tooltip, content=mode_text(viewer))
    await user.should_see(kind=ui.tooltip, content=tier_text(viewer, AccessTier.VIEW, read_principals()))
    await user.should_see(kind=ui.tooltip, content="chat-view")  # the principal is the name's tooltip


def test_the_tier_tooltip_says_where_the_tier_comes_from() -> None:
    profile = scripted_profile(principal="chat-p")
    auth_off = tier_text(profile, AccessTier.ADMIN, None)
    assert auth_off and "chat-p" not in auth_off  # no roster: no principal to name
    roster = [AgentPrincipal(name="chat-p", tier=AccessTier.VIEW)]
    raised = tier_text(profile, AccessTier.ADMIN, roster)  # open: it counts as admin
    own = tier_text(profile, AccessTier.VIEW, roster)
    assert all(fact in raised for fact in ("chat-p", "view", "admin"))
    assert all(fact in own for fact in ("chat-p", "view")) and "admin" not in own


@pytest.mark.anyio
async def test_with_no_agent_only_the_guide_is_offered_and_the_endpoints_have_their_own_pane(
    user: User, chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = make_state(tmp_path, "", monkeypatch)
    editor = (await open_editors(user, state, make_context(state, None), AgentsEditor))[1][0]
    await user.should_see(marker="agents-none-guide", content="Open the guide")
    await user.should_not_see("No agent profile")
    await user.should_see(marker="endpoints-header")
    await user.should_see("LLM endpoints")
    splitter = _element(user, "agents-split")
    assert splitter.value == 25  # no agent: the endpoints get the room
    with user.client:
        splitter.value = 40  # dragged
    editor.wrapper.redraw()
    assert _element(user, "agents-split").value == 40  # a redraw keeps where it was dragged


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
async def test_a_menu_closes_after_its_command(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    menu = _menu(user, "agent-menu-viewer")
    menu.open()
    user.find(marker="agent-edit-viewer").click()
    await user.should_see(marker="agent-dialog")
    assert menu.value is False


@pytest.mark.anyio
async def test_the_menu_asks_the_volumes_editor_for_the_agents_folder_and_writes_no_volume(
    user: User, state: ChatState, chat_home: Path
) -> None:
    bus, _ = await open_editors(user, state, make_context(state, None), AgentsEditor)
    volumes_file = get_volume_store().path
    _menu(user, "agent-menu-viewer").open()
    user.find(marker="agent-make-volume-viewer").click()
    folder = own_folder("viewer")
    assert folder.is_dir()  # made, so the Volumes editor accepts it as a location
    assert bus.published[-1] == RevealAddVolume(
        name="agent-viewer",
        volume_label="Agent Viewer",
        description="The folder the agent Viewer starts in",
        location=str(folder),
    )
    assert not volumes_file.exists()
    assert not [v for v in list_volumes() if v.location == folder]


@pytest.mark.anyio
async def test_the_menu_names_a_volume_at_the_folder_and_offers_the_item_again_once_it_is_removed(
    user: User, state: ChatState, chat_home: Path
) -> None:
    folder = own_folder("viewer")
    folder.mkdir(parents=True)
    get_volume_store().add(
        "user:volume:mine", label="My viewer folder", description="", location=folder
    )  # the user, in the Volumes editor
    bus, _ = await open_editors(user, state, make_context(state, None), AgentsEditor)
    _menu(user, "agent-menu-viewer").open()
    await user.should_see(marker="agent-volume-viewer")
    await user.should_see("Its folder is the volume My viewer folder")
    await user.should_not_see(marker="agent-make-volume-viewer")
    get_volume_store().remove("user:volume:mine")
    await user.should_see(marker="agent-volume-viewer")  # nothing redraws without the signal
    bus.broadcast(VolumesChanged())
    _menu(user, "agent-menu-viewer").open()  # the redraw drew a new menu
    await user.should_see(marker="agent-make-volume-viewer")
    await user.should_not_see(marker="agent-volume-viewer")
    state.delete_profile("viewer")
    assert folder.is_dir()  # deleting the agent leaves its folder


def test_a_folder_volume_is_found_by_its_location_its_suggested_name_first(chat_home: Path) -> None:
    profile = scripted_profile(name="viewer")
    folder = own_folder("viewer")
    folder.mkdir(parents=True)
    assert folder_volume(profile) is None
    store = get_volume_store()
    store.add("user:volume:other", label="Other", description="", location=folder)
    store.add("user:volume:agent-viewer", label="Agent", description="", location=folder)
    found = folder_volume(profile)
    assert found is not None and found.key == "user:volume:agent-viewer"
    store.update("user:volume:agent-viewer", location=chat_home / "elsewhere")
    found = folder_volume(profile)
    assert found is not None and found.key == "user:volume:other"
    store.remove("user:volume:other")
    assert folder_volume(profile) is None  # moved away or deleted: no longer the agent's folder


def _menu(user: User, mark: str) -> ui.menu:
    """Return the menu of the ⋮ button marked ``mark``."""
    return next(e for e in _element(user, mark).descendants() if isinstance(e, ui.menu))
