"""What a chat shows: its entries, in order, each with a revision the editor compares.

Every entry is a plain dataclass, so a later slice can store a transcript as JSON
and show it again after a restart. An entry changes in place (streamed text grows,
a tool call's status moves, a permission is answered) and bumps its ``rev``; the
editor redraws only the entries whose ``rev`` it has not shown.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

USER = "user"
AGENT = "agent"
THOUGHT = "thought"
TOOL = "tool"
PERMISSION = "permission"
NOTICE = "notice"

# Permission states.
OPEN = "open"
ANSWERED = "answered"
CANCELLED = "cancelled"
"""The turn was cancelled before anyone answered; the agent got the *cancelled* outcome."""
WITHDRAWN = "withdrawn"
"""The agent withdrew the request before anyone answered."""

_ids = itertools.count(1)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _next_id() -> str:
    return f"e{next(_ids)}"


@dataclass(kw_only=True)
class Entry:
    """One row of the transcript."""

    id: str = field(default_factory=_next_id)
    kind: str
    at: str = field(default_factory=_now)
    rev: int = 0
    """Bumped on every change, so a viewer knows what to redraw."""

    def touch(self) -> None:
        """Record that the entry changed."""
        self.rev += 1


@dataclass(kw_only=True)
class TextEntry(Entry):
    """Text a person sent (``user``), the agent's answer (``agent``) or its thinking (``thought``)."""

    text: str = ""
    by: str | None = None
    """Who sent a ``user`` entry; ``None`` when authentication is off or for the agent."""


@dataclass(kw_only=True)
class ToolEntry(Entry):
    """A tool call the agent reported, with its latest status."""

    kind: str = TOOL
    tool_call_id: str
    title: str = ""
    tool_kind: str | None = None
    """ACP's hint: ``read``, ``edit``, ``execute``, ``fetch``, ``other``…"""
    status: str | None = None
    """``pending``, ``in_progress``, ``completed`` or ``failed``."""
    raw_input: Any = None
    raw_output: Any = None


@dataclass(frozen=True)
class PermissionChoice:
    """One of the options the agent offered."""

    option_id: str
    name: str
    kind: str
    """``allow_once``, ``allow_always``, ``reject_once`` or ``reject_always``: a hint for the look only."""


@dataclass(kw_only=True)
class PermissionEntry(Entry):
    """A permission the agent asked for, and how it was answered."""

    kind: str = PERMISSION
    title: str = ""
    tool_kind: str | None = None
    tool_call_id: str | None = None
    raw_input: Any = None
    options: list[PermissionChoice] = field(default_factory=list)
    state: str = OPEN
    chosen: str | None = None
    """The ``option_id`` picked, when ``state`` is ``answered``."""
    answered_by: str | None = None

    @property
    def is_open(self) -> bool:
        """Return whether the request still waits for a person."""
        return self.state == OPEN

    def chosen_name(self) -> str | None:
        """Return the label of the option picked, if any."""
        for option in self.options:
            if option.option_id == self.chosen:
                return option.name
        return None


@dataclass(kw_only=True)
class NoticeEntry(Entry):
    """Something the studio says about the chat: started, stopped, an error."""

    kind: str = NOTICE
    text: str = ""
    tone: str = "info"
    """``info``, ``warning`` or ``error``."""
    detail: str | None = None
    """Longer text shown folded, such as the end of the agent's log."""
