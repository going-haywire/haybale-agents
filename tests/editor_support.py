"""Helpers for the editor tests: a simulated page, a signal bus, a session context."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from nicegui import ui
from nicegui.testing import User

from chat_support import until
from haybale_agents.chat.session import READY, Chat
from haybale_agents.chat.signals import (
    ChatChanged,
    ConversationsChanged,
    ProfilesChanged,
    ShowChat,
    ShowGuide,
)
from haybale_agents.states.chat_state import ChatState
from haybale_agents.states.chat_view import ChatView
from haybale_agents.states.guide_view import GuideView
from haybale_agents.states.llm_state import LlmState
from haywire.api.workbench import VolumesChanged


def backends() -> list[object]:
    """The anyio backends: asyncio, and uvloop, which the studio runs on."""
    params: list[object] = [pytest.param("asyncio", id="asyncio")]
    try:
        import uvloop  # noqa: F401
    except ImportError:
        return params
    return [*params, pytest.param(("asyncio", {"use_uvloop": True}), id="uvloop")]


class Bus:
    """Delivers signals to the open editors, as the studio's dispatcher does."""

    def __init__(self) -> None:
        self.editors: list[tuple[Any, Any]] = []
        self.published: list[Any] = []

    def broadcast(self, signal: Any) -> None:
        for editor, context in list(self.editors):
            handler = _handler(editor, signal)
            if handler is not None:
                handler(context, signal)

    def publish(self, signal: Any) -> None:
        """A session's own publish: recorded, and delivered like a broadcast."""
        self.published.append(signal)
        self.broadcast(signal)


def _handler(editor: Any, signal: Any) -> Callable[[Any, Any], None] | None:
    names = {
        ChatChanged: "_on_chat_changed",
        ProfilesChanged: "_on_profiles_changed",
        ConversationsChanged: "_on_conversations_changed",
        ShowChat: "_on_show_chat",
        ShowGuide: "_on_show_guide",
        VolumesChanged: "_on_volumes_changed",
    }
    name = names.get(type(signal))
    return getattr(editor, name, None) if name else None


def make_state(tmp_path: Path, text: str | None, monkeypatch: pytest.MonkeyPatch) -> ChatState:
    """Return a chat state reading ``profiles.toml`` in ``tmp_path``, with a project open."""
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    monkeypatch.setattr("haybale_agents.states.chat_state._project_root", lambda: project)
    state = ChatState()
    state._profiles_path = tmp_path / "profiles.toml"
    state._conversations_dir = tmp_path / "conversations"
    if text is not None:
        state._profiles_path.write_text(text, encoding="utf-8")
    return state


def make_context(
    state: ChatState, principal: str | None, *, local: bool = True, bus: Bus | None = None
) -> MagicMock:
    """Return a session context of ``principal``; ``local``: its browser is on this machine."""
    from haywire.api.workbench import AccessTier, resolve_tier

    context = MagicMock()
    llm = LlmState()
    llm._profiles_path = state.profiles_path  # one file: agents and LLM endpoints
    context.app_data = {ChatState: state, LlmState: llm}
    context.data = {ChatView: ChatView(), GuideView: GuideView()}
    context.principal = principal
    context.from_loopback = local
    context.can_admin = lambda: resolve_tier(principal).satisfies(AccessTier.ADMIN)
    if bus is not None:
        context.session.publish = bus.publish
    return context


async def open_editors(user: User, state: ChatState, context: Any, *classes: type) -> tuple[Bus, list[Any]]:
    """Open an editor of each of ``classes`` in one simulated page, sharing ``context``."""
    bus = Bus()
    state._dispatcher = lambda: bus  # type: ignore[assignment]
    context.app_data[LlmState]._dispatcher = lambda: bus  # type: ignore[attr-defined]
    context.session.publish = bus.publish
    editors: list[Any] = []

    @ui.page("/")
    def page() -> None:
        for cls in classes:
            editor = cls(MagicMock())
            container = ui.column()

            def redraw(editor: Any = editor, container: ui.element = container) -> None:
                container.clear()
                editor.draw(context, container)

            editor.wrapper.redraw.side_effect = redraw
            editor.draw(context, container)
            editors.append(editor)
            bus.editors.append((editor, context))

    await user.open("/")
    assert len(editors) == len(classes)
    return bus, editors


async def started(state: ChatState, name: str) -> Chat:
    """Start profile ``name``'s agent and wait until it is ready."""
    chat = state.start(name, by="admin")
    await until(lambda: chat.status == READY)
    return chat


async def stop_all(state: ChatState) -> None:
    """Stop every chat's agent and wait for it."""
    for chat in list(state.chats.values()):
        chat.stop()
        await chat.wait_idle()
