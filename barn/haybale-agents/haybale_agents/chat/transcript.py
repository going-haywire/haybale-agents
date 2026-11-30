"""What a chat shows: its entries, in order, each with a revision the editor compares.

Every entry is a plain dataclass that :func:`entry_to_dict` turns into JSON for the
stored conversation (``chat.history``) and :func:`entry_from_dict` reads back. An
entry changes in place (streamed text grows, a tool call's status moves, a
permission is answered) and bumps its ``rev``; the editor redraws only the entries
whose ``rev`` it has not shown. Neither ``id`` nor ``rev`` is stored: an entry read
back gets a new id.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import asdict, dataclass, field, fields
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


_TEXT_KINDS = (USER, AGENT, THOUGHT)
_NOT_STORED = ("id", "rev")


class EntryError(ValueError):
    """A stored entry is not one this version can read."""


def entry_to_dict(entry: Entry) -> dict[str, Any]:
    """Return ``entry`` as a JSON-ready dict, without its ``id`` and ``rev``."""
    data = asdict(entry)
    for key in _NOT_STORED:
        data.pop(key, None)
    return data


_STRINGS = {"kind", "at", "text", "title", "tone"}
_OPTIONAL_STRINGS = {"by", "tool_kind", "status", "tool_call_id", "chosen", "answered_by", "detail"}


def entry_from_dict(data: object) -> Entry:
    """Return the entry ``data`` describes, with a new id.

    Raises:
        EntryError: If ``data`` is not an entry of a known kind with fields of the right types.
    """
    if not isinstance(data, dict):
        raise EntryError("an entry must be an object")
    kind = data.get("kind")
    cls: type[Entry]
    if kind in _TEXT_KINDS:
        cls = TextEntry
    elif kind == TOOL:
        cls = ToolEntry
    elif kind == PERMISSION:
        cls = PermissionEntry
    elif kind == NOTICE:
        cls = NoticeEntry
    else:
        raise EntryError(f"unknown entry kind {kind!r}")
    known = {f.name for f in fields(cls)} - set(_NOT_STORED)
    unknown = sorted(set(data) - known)
    if unknown:
        raise EntryError(f"a {kind} entry has unknown fields {', '.join(unknown)}")
    values = dict(data)
    for key, value in values.items():
        if key in _STRINGS and not isinstance(value, str):
            raise EntryError(f"a {kind} entry's {key!r} must be a string")
        if key in _OPTIONAL_STRINGS and value is not None and not isinstance(value, str):
            raise EntryError(f"a {kind} entry's {key!r} must be a string or null")
    if cls is PermissionEntry:
        values["options"] = [_choice(option) for option in values.get("options") or []]
    try:
        return cls(**values)
    except TypeError as exc:  # a required field is missing
        raise EntryError(f"a {kind} entry is incomplete: {exc}") from exc


def _choice(data: object) -> PermissionChoice:
    if not isinstance(data, dict) or set(data) != {"option_id", "name", "kind"}:
        raise EntryError("a permission option must have option_id, name and kind")
    if not all(isinstance(value, str) for value in data.values()):
        raise EntryError("a permission option's fields must be strings")
    return PermissionChoice(data["option_id"], data["name"], data["kind"])


def _compact(value: Any, limit: int = 600) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines())


def transcript_markdown(entries: list[Entry], *, agent: str, title: str | None = None) -> str:
    """Return the conversation as Markdown, to copy and paste elsewhere.

    Args:
        entries: The chat's transcript, in order.
        agent: The name that heads the agent's answers.
        title: A first heading; ``None`` leaves it out.
    """
    blocks: list[str] = [f"# {title}"] if title else []
    for entry in entries:
        if isinstance(entry, TextEntry):
            if entry.kind == USER:
                blocks.append(f"**{entry.by or 'You'}:**\n\n{entry.text}")
            elif entry.kind == THOUGHT:
                blocks.append(_quote(f"*Thinking:* {entry.text}"))
            else:
                blocks.append(f"**{agent}:**\n\n{entry.text}")
        elif isinstance(entry, ToolEntry):
            kind = f" ({entry.tool_kind})" if entry.tool_kind else ""
            lines = [f"- Tool: {entry.title or entry.tool_call_id}{kind}, {entry.status or 'reported'}"]
            if entry.raw_input is not None:
                lines.append(f"  - input: `{_compact(entry.raw_input)}`")
            if entry.raw_output is not None:
                lines.append(f"  - output: `{_compact(entry.raw_output)}`")
            blocks.append("\n".join(lines))
        elif isinstance(entry, PermissionEntry):
            kind = f" ({entry.tool_kind})" if entry.tool_kind else ""
            if entry.state == ANSWERED:
                by = f" by {entry.answered_by}" if entry.answered_by else ""
                outcome = f"answered {entry.chosen_name() or entry.chosen}{by}"
            else:
                outcome = entry.state
            options = ", ".join(option.name for option in entry.options)
            blocks.append(f"- Permission asked: {entry.title}{kind}; options {options}; {outcome}")
        elif isinstance(entry, NoticeEntry):
            text = f"*{entry.text}*"
            if entry.detail:
                text += f"\n\n```text\n{entry.detail}\n```"
            blocks.append(text)
    return "\n\n".join(blocks) + "\n"
