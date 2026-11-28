"""ChatEditor in a simulated page: empty states, the warning, a turn, a permission card, cancel."""

from __future__ import annotations

import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from nicegui import ui
from nicegui.testing import User
from nicegui.testing.user_simulation import user_simulation

from chat_support import AGENT, until
from haybale_agents.chat.session import READY, RUNNING
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.states.chat_state import SHARED_CHAT, ChatState
from haywire.api.workbench import AccessTier, OpenBehavior, SlotName, hui

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

PROFILE = f"""
[agents.scripted]
label = "Scripted"
command = [{sys.executable!r}, {str(AGENT)!r}]
principal = "chat-test"
"""


def _backends() -> list[object]:
    backends: list[object] = [pytest.param("asyncio", id="asyncio")]
    try:
        import uvloop  # noqa: F401
    except ImportError:
        return backends
    # The studio runs on uvloop; the chat must start its agent there too.
    return [*backends, pytest.param(("asyncio", {"use_uvloop": True}), id="uvloop")]


@pytest.fixture(params=_backends())
def anyio_backend(request: pytest.FixtureRequest) -> object:
    return request.param


@pytest.fixture
async def user() -> AsyncGenerator[User, None]:
    async with user_simulation() as u:
        yield u


class _Bus:
    """Delivers the state's signals to the open editor, as the studio's dispatcher does."""

    def __init__(self) -> None:
        self.editor: ChatEditor | None = None
        self.context: Any = None

    def broadcast(self, signal: Any) -> None:
        if self.editor is not None:
            self.editor._on_chat_changed(self.context, signal)


@pytest.fixture
def state(chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ChatState:
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setattr("haybale_agents.states.chat_state._project_root", lambda: project)
    s = ChatState()
    s._profiles_path = tmp_path / "profiles.toml"
    s._profiles_path.write_text(PROFILE, encoding="utf-8")
    return s


def _context(state: ChatState, principal: str | None) -> MagicMock:
    context = MagicMock()
    context.app_data = {ChatState: state}
    context.principal = principal
    return context


async def _open(user: User, state: ChatState, *, principal: str | None = "admin") -> ChatEditor:
    bus = _Bus()
    state._dispatcher = lambda: bus  # type: ignore[assignment]
    context = _context(state, principal)

    @ui.page("/")
    def page() -> None:
        editor = ChatEditor(MagicMock())
        editor.draw(context, ui.column())
        bus.editor, bus.context = editor, context

    await user.open("/")
    assert bus.editor is not None
    return bus.editor


async def _stop(state: ChatState) -> None:
    chat = state.chat(SHARED_CHAT)
    if chat is not None:
        chat.stop()
        await chat.wait_idle()


def test_identity_puts_it_in_aside_for_admins_only() -> None:
    identity = ChatEditor.class_identity
    assert identity.label == "Chat"
    assert identity.default_slot is SlotName.ASIDE
    assert identity.opens is OpenBehavior.REQUIRED
    assert identity.requires is AccessTier.ADMIN


@pytest.mark.anyio
async def test_without_a_profile_it_says_where_to_write_one(user: User, state: ChatState) -> None:
    state.profiles_path.unlink()
    editor = await _open(user, state)
    await user.should_see("No agent profile")
    await user.should_see(str(state.profiles_path), retries=1)
    user.find(marker="chat-reread").click()
    editor.wrapper.redraw.assert_called_once()


@pytest.mark.anyio
async def test_a_broken_profile_shows_its_problem(user: User, state: ChatState) -> None:
    state.profiles_path.write_text("[agents.x]\nprincipal = 'p'\n", encoding="utf-8")
    await _open(user, state)
    await user.should_see("The agent profile has a problem")
    await user.should_see("'command' must be a non-empty list of strings", retries=1)


@pytest.mark.anyio
async def test_with_authentication_off_it_warns_that_the_agent_is_unbounded(
    user: User, state: ChatState
) -> None:
    await _open(user, state, principal=None)
    await user.should_see(marker="chat-auth-off")


@pytest.mark.anyio
async def test_with_authentication_on_there_is_no_warning(user: User, state: ChatState) -> None:
    await _open(user, state, principal="admin")
    await user.should_see("as chat-test")
    await user.should_not_see(marker="chat-auth-off")


@pytest.mark.anyio
async def test_send_starts_the_agent_and_shows_its_answer(
    user: User, state: ChatState, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = await _open(user, state)
    user.find(marker="chat-prompt").type("hello agent")
    user.find(marker="chat-send").click()
    chat = state.chat(SHARED_CHAT)
    assert chat is not None
    try:
        await until(lambda: chat.status == READY and len(chat.entries) >= 4)
        await user.should_see(marker="chat-agent", content="hello agent")
        await user.should_see(marker="chat-user")
        await user.should_see("admin", retries=1)
        await user.should_see("Ready")
        assert editor._prompt is not None and editor._prompt.value == ""
        copied: list[str] = []

        async def fake_copy(text: str) -> None:
            copied.append(text)

        monkeypatch.setattr(hui, "perform_copy", fake_copy)
        user.find(marker="chat-copy").click()
        await until(lambda: bool(copied))
        assert copied[0].startswith("# Chat with Scripted agent 1.0\n")
        assert "**admin:**\n\nhello agent" in copied[0]
        assert "**Scripted agent 1.0:**\n\nhello agent" in copied[0]
    finally:
        await _stop(state)


@pytest.mark.anyio
async def test_a_permission_card_offers_the_agents_options_and_answers_with_the_click(
    user: User, state: ChatState
) -> None:
    editor = await _open(user, state)
    chat = state.chat(SHARED_CHAT)
    assert chat is not None
    try:
        chat.start(by="admin", then_send="/permit")
        await until(lambda: bool(chat.open_permissions()))
        await user.should_see("Write hello.txt")
        assert editor._tab_state(_context(state, "admin")) == (1, True)
        user.find(marker="chat-option-yes").click()
        await until(lambda: chat.status == READY)
        await user.should_see("Answered: Allow once by admin")
        await user.should_see(marker="chat-agent", content="chose yes")
        assert editor._tab_state(_context(state, "admin")) == (0, False)
    finally:
        await _stop(state)


@pytest.mark.anyio
async def test_cancel_stops_the_turn(user: User, state: ChatState) -> None:
    await _open(user, state)
    chat = state.chat(SHARED_CHAT)
    assert chat is not None
    try:
        chat.start(then_send="/slow")
        await until(lambda: chat.status == RUNNING)
        await user.should_see(marker="chat-cancel")
        user.find(marker="chat-cancel").click()
        await until(lambda: chat.status == READY)
        await user.should_see("Cancelled.")
        await user.should_not_see(marker="chat-cancel")
    finally:
        await _stop(state)
