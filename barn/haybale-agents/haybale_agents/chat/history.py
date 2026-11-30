"""Stored conversations: one JSON file per conversation, kept for the user across projects.

The files are in ``~/.haywire/db/haybale_agents/conversations/<id>.json``, readable by
the user alone (``0600``), and each write replaces the whole file atomically. Every
studio of the user shares the folder; the last write wins. A file looks like this::

    {
      "format": "haybale-agents.conversation",
      "version": 1,
      "id": "3f9c…",                       # the file's name
      "agent": "opencode",                 # the agent profile's name
      "project": "/home/ada/myproject",    # the project it was started in
      "title": null,                       # the name an admin gave it, or null
      "agent_title": "Tidy the mixer graph",   # the title the agent reported, or null
      "session_id": "ses_…",               # the agent's session, null until one opened
      "agent_name": "OpenCode",            # the agent's name from initialize
      "agent_info": "OpenCode 2.4.3",
      "cwd": "/home/ada/.haywire/db/haybale_agents/volumes/opencode",
      "created_at": "2026-11-29T14:02:11+00:00",
      "updated_at": "2026-11-29T14:20:40+00:00",
      "entries": [{"kind": "user", "at": "…", "text": "…", "by": "ada"}, …]
    }

The entries are ``chat.transcript``'s, without ``id`` and ``rev``. A file of a newer
``version`` is left in place and not shown; a file that cannot be read is renamed
to ``<id>.unreadable-<time>.json`` and an empty conversation never replaces it.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from haybale_agents.chat.transcript import (
    PERMISSION,
    USER,
    WITHDRAWN,
    Entry,
    EntryError,
    PermissionEntry,
    TextEntry,
    entry_from_dict,
    entry_to_dict,
)
from haywire.api import library_storage_dir

logger = logging.getLogger(__name__)

FORMAT = "haybale-agents.conversation"
FORMAT_VERSION = 1
FOLDER = "conversations"
TITLE_MAX = 120
NAME_FROM_PROMPT_MAX = 60
NEW_NAME = "New conversation"

_FILE_RE = re.compile(r"^[0-9a-f]{32}\.json$")
_UNREADABLE_RE = re.compile(r"^[0-9a-f]{32}\.unreadable-[0-9TZ-]+\.json$")
_META = (
    "agent",
    "project",
    "title",
    "agent_title",
    "session_id",
    "agent_name",
    "agent_info",
    "cwd",
    "created_at",
    "updated_at",
)
_REQUIRED = ("agent", "created_at", "updated_at")


class HistoryError(ValueError):
    """A conversation file cannot be read or written."""


def now() -> str:
    """Return the time now, as stored."""
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(kw_only=True)
class Conversation:
    """One stored conversation with one agent."""

    id: str = field(default_factory=lambda: uuid4().hex)
    agent: str
    """The agent profile's name."""
    project: str | None = None
    """The project folder it was started in; ``None`` when none was open."""
    title: str | None = None
    """The name an admin gave it."""
    agent_title: str | None = None
    """The title the agent reported (``session_info_update``)."""
    session_id: str | None = None
    agent_name: str | None = None
    """The agent's name from ``initialize``: a session is picked up only by the same agent."""
    agent_info: str | None = None
    cwd: str | None = None
    created_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    entries: list[Entry] = field(default_factory=list)

    @property
    def name(self) -> str:
        """Return what the conversation is called: an admin's name, the agent's title, the first prompt."""
        if self.title:
            return self.title
        if self.agent_title:
            return self.agent_title
        first = next((e for e in self.entries if isinstance(e, TextEntry) and e.kind == USER), None)
        if first is not None:
            line = first.text.strip().splitlines()[0] if first.text.strip() else ""
            if line:
                return line if len(line) <= NAME_FROM_PROMPT_MAX else line[:NAME_FROM_PROMPT_MAX] + "…"
        return NEW_NAME

    @property
    def said_anything(self) -> bool:
        """Return whether a person sent a prompt; only then is the conversation stored."""
        return any(isinstance(e, TextEntry) and e.kind == USER for e in self.entries)


def check_title(title: str | None) -> str | None:
    """Return ``title`` cleaned up, or ``None`` for an empty one (the automatic name).

    Raises:
        HistoryError: If it is longer than one line of ``TITLE_MAX`` characters.
    """
    if title is None:
        return None
    title = title.strip()
    if not title:
        return None
    if "\n" in title or len(title) > TITLE_MAX:
        raise HistoryError(f"A name is one line of at most {TITLE_MAX} characters.")
    return title


class EntryCache:
    """The stored form of each entry, kept until the entry changes (its ``rev``)."""

    def __init__(self) -> None:
        self._dicts: dict[str, tuple[int, dict[str, Any]]] = {}

    def to_dict(self, conversation: Conversation, entries: list[Entry]) -> dict[str, Any]:
        """Return the file's content for ``conversation`` with ``entries``; never mutated later."""
        stored: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in entries:
            seen.add(entry.id)
            cached = self._dicts.get(entry.id)
            if cached is None or cached[0] != entry.rev:
                cached = (entry.rev, entry_to_dict(entry))
                self._dicts[entry.id] = cached
            stored.append(cached[1])
        for gone in set(self._dicts) - seen:
            del self._dicts[gone]
        data: dict[str, Any] = {"format": FORMAT, "version": FORMAT_VERSION, "id": conversation.id}
        for key in _META:
            data[key] = getattr(conversation, key)
        data["entries"] = stored
        return data


def from_dict(data: object) -> Conversation:
    """Return the conversation a file of this version holds.

    A permission request still open when the file was written is *withdrawn*: the
    agent that asked is gone.

    Raises:
        HistoryError: If ``data`` is not such a file.
    """
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise HistoryError(f"not a {FORMAT} file")
    if data.get("version") != FORMAT_VERSION:
        raise HistoryError(f"version {data.get('version')!r}, this version reads {FORMAT_VERSION}")
    for key in _REQUIRED:
        if not isinstance(data.get(key), str):
            raise HistoryError(f"{key!r} must be a string")
    for key in _META:
        value = data.get(key)
        if value is not None and not isinstance(value, str):
            raise HistoryError(f"{key!r} must be a string or null")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise HistoryError("'entries' must be a list")
    try:
        loaded = [entry_from_dict(item) for item in entries]
    except EntryError as exc:
        raise HistoryError(str(exc)) from exc
    for entry in loaded:
        if entry.kind == PERMISSION and isinstance(entry, PermissionEntry) and entry.is_open:
            entry.state = WITHDRAWN
    conversation_id = data.get("id")
    if not isinstance(conversation_id, str):
        raise HistoryError("'id' must be a string")
    return Conversation(id=conversation_id, entries=loaded, **{key: data.get(key) for key in _META})


@dataclass
class Listing:
    """What the folder holds for one agent (or all)."""

    conversations: list[Conversation]
    """Newest first."""
    newer: int = 0
    """Files written by a newer haybale-agents: left in place, not shown."""
    set_aside: list[Path] = field(default_factory=list)
    """Files that could not be read, renamed aside (every agent's, since their agent is unknown)."""


class ConversationStore:
    """The folder of stored conversations.

    Args:
        folder: Where the files are (default: ``conversations/`` in the library's storage).
    """

    def __init__(self, folder: Path | None = None) -> None:
        self._folder = folder
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[tuple[int, int], Conversation | None, str | None]] = {}
        """Per file name: (mtime_ns, size), the conversation read, or the agent of a newer file."""
        self._written: dict[str, int] = {}
        self._forgotten: set[str] = set()

    @property
    def folder(self) -> Path:
        """Return the folder (it need not exist)."""
        return self._folder if self._folder is not None else library_storage_dir(__name__) / FOLDER

    def path(self, conversation_id: str) -> Path:
        """Return the file of conversation ``conversation_id``."""
        return self.folder / f"{conversation_id}.json"

    # -- reading -------------------------------------------------------------

    def list(self, agent: str | None = None) -> Listing:
        """Return the stored conversations of ``agent`` (``None``: every agent's), newest first.

        A file read before is read again only when it changed on disk. A file that
        cannot be read is renamed aside here.
        """
        listing = Listing(conversations=[])
        folder = self.folder
        if not folder.is_dir():
            return listing
        for path in sorted(folder.iterdir()):
            if _UNREADABLE_RE.match(path.name):
                listing.set_aside.append(path)
                continue
            if not _FILE_RE.match(path.name):
                continue
            conversation, newer_agent, aside = self._read_cached(path)
            if aside is not None:
                listing.set_aside.append(aside)
            elif newer_agent is not None:
                if agent is None or newer_agent == agent:
                    listing.newer += 1
            elif conversation is not None and (agent is None or conversation.agent == agent):
                listing.conversations.append(conversation)
        listing.conversations.sort(key=lambda c: c.updated_at, reverse=True)
        return listing

    def get(self, conversation_id: str) -> Conversation | None:
        """Return conversation ``conversation_id`` read from its file, or ``None``.

        Each call returns a fresh object, so a chat can change its entries.
        """
        path = self.path(conversation_id)
        if not _FILE_RE.match(path.name) or not path.is_file():
            return None
        try:
            return from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError, ValueError):
            return None

    def _read_cached(self, path: Path) -> tuple[Conversation | None, str | None, Path | None]:
        """Return (the conversation, the agent of a newer file, where a broken file went)."""
        try:
            stat = path.stat()
        except OSError:
            return None, None, None
        key = (stat.st_mtime_ns, stat.st_size)
        cached = self._cache.get(path.name)
        if cached is not None and cached[0] == key:
            return cached[1], cached[2], None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return None, None, self._set_aside(path, exc)
        if isinstance(data, dict) and data.get("format") == FORMAT:
            version = data.get("version")
            if isinstance(version, int) and version > FORMAT_VERSION:
                agent = data.get("agent")
                newer = agent if isinstance(agent, str) else ""
                self._cache[path.name] = (key, None, newer)
                return None, newer, None
        try:
            conversation = from_dict(data)
        except HistoryError as exc:
            return None, None, self._set_aside(path, exc)
        self._cache[path.name] = (key, conversation, None)
        return conversation, None, None

    def _set_aside(self, path: Path, reason: Exception) -> Path | None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        target = path.with_name(f"{path.stem}.unreadable-{stamp}.json")
        try:
            os.replace(path, target)
        except OSError:
            return None
        self._cache.pop(path.name, None)
        logger.warning("set aside the unreadable conversation file %s: %s", path, reason)
        return target

    # -- writing -------------------------------------------------------------

    def write(self, data: dict[str, Any], generation: int) -> None:
        """Write a conversation's ``data`` atomically, unless a newer ``generation`` was written.

        Safe from any thread; the writes of one conversation never go back in time.

        Raises:
            HistoryError: If the file cannot be written.
        """
        conversation_id = data["id"]
        text = json.dumps(data, ensure_ascii=False, indent=1, default=str)
        with self._lock:
            if conversation_id in self._forgotten:
                return
            if generation <= self._written.get(conversation_id, -1):
                return
            self._replace(self.path(conversation_id), text)
            self._written[conversation_id] = generation

    def delete(self, conversation_id: str) -> bool:
        """Remove conversation ``conversation_id``; a write still on its way is dropped.

        Returns whether a file was there.
        """
        with self._lock:
            self._forgotten.add(conversation_id)
            path = self.path(conversation_id)
            self._cache.pop(path.name, None)
            try:
                path.unlink()
            except FileNotFoundError:
                return False
            except OSError as exc:
                raise HistoryError(f"{path}: {exc}") from exc
            return True

    def deleted(self, conversation_id: str) -> bool:
        """Return whether conversation ``conversation_id`` was deleted through this store."""
        return conversation_id in self._forgotten

    def delete_agent(self, agent: str) -> int:
        """Remove every conversation of ``agent``; return how many there were."""
        return sum(self.delete(c.id) for c in self.list(agent).conversations)

    def _replace(self, path: Path, text: str) -> None:
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            temp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(text)
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
        except OSError as exc:
            raise HistoryError(f"{path}: {exc}") from exc
