"""Signals published by the chat state."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from haywire.api.workbench import Signal


@dataclass(frozen=True)
class ChatChanged(Signal):
    """A chat's transcript or status changed. Cross-session.

    Subscribers re-read ``ChatState.chat(chat_id)``. Streamed text arrives as many
    small changes; the state sends at most one of these per chat every 50 ms.
    """

    chat_id: str = ""
    cross_session: ClassVar[bool] = True


@dataclass(frozen=True)
class ProfilesChanged(Signal):
    """The profiles file was written. Cross-session.

    Subscribers re-read ``ChatState.profiles()``.
    """

    cross_session: ClassVar[bool] = True


@dataclass(frozen=True)
class ConversationsChanged(Signal):
    """A stored conversation of agent ``agent`` was made, renamed or deleted. Cross-session.

    Subscribers re-read ``ChatState.conversations(agent)``. A conversation's entries
    changing does not send it (``ChatChanged`` does).
    """

    agent: str = ""
    cross_session: ClassVar[bool] = True


@dataclass(frozen=True)
class ShowChat(Signal):
    """Bring chat ``chat_id`` to the front of this session's chat editor."""

    chat_id: str = ""


@dataclass(frozen=True)
class ShowGuide(Signal):
    """Turn this session's Guide editor to ``page`` (a slug), at heading ``anchor`` if given."""

    page: str = ""
    anchor: str = ""
