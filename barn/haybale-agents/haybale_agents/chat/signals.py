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
