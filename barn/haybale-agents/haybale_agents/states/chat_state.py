"""ChatState — the studio's chats with agents, each with its own agent process."""

from __future__ import annotations

import asyncio
import atexit
import itertools
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

from haybale_agents.chat.access import Principals, may_see, principal_problem, read_principals
from haybale_agents.chat.history import (
    Conversation,
    ConversationStore,
    EntryCache,
    HistoryError,
    Listing,
    check_title,
)
from haybale_agents.chat.profiles import (
    AgentProfile,
    ProfileError,
    delete_profile,
    load_profiles,
    profiles_path,
    save_profile,
)
from haybale_agents.chat.session import Chat, ensure_profile_volume
from haybale_agents.chat.signals import ChatChanged, ConversationsChanged, ProfilesChanged
from haywire.api import get_workspace_root
from haywire.api.workbench import AccessTier, AppState, resolve_tier, state

logger = logging.getLogger(__name__)

_EMIT_INTERVAL_S = 0.05
_SAVE_DELAY_S = 1.0


class ChatRefused(RuntimeError):
    """A chat cannot start: its profile is gone, its principal is not in the roster, or its conversation is gone."""


@state(
    label="Chat",
    description="The chats with agents: each agent process, its session and its transcript",
)
class ChatState(AppState):
    """Holds the chats, one per agent profile; each owns one agent process.

    Nothing here belongs to a browser session: a chat lives as long as the studio
    (or until the library reloads, or an admin closes it), and every session that
    may see its agent reads the same transcript. Several chats run at once, so
    agents can be tried side by side. Starting, stopping and closing are an
    admin's acts (the Agents editor); who may see and write is in ``chat.access``.

    A chat shows one conversation at a time, stored in ``chat.history`` from its first
    prompt: within a second of a change, at once when a turn ends or the agent stops,
    and when the studio exits. An agent's stored conversations stay when its chat
    closes and go with its profile. A chat opened while the agent has stored
    conversations shows none until an admin picks one (the picker); only admins see
    such a chat.

    ```python
    chat = state.open("opencode", by="admin")   # the picker, or a new conversation
    state.start("opencode", by="admin", new=True)            # a new conversation
    state.start("opencode", by="admin", conversation=conv_id)  # continue a stored one
    chat.send("List the open graphs", by="ada")
    state.visible_chats("ada", read_principals())
    state.close("opencode")                     # its conversation stays stored
    ```
    """

    def __init__(self) -> None:
        super().__init__()
        self.chats: dict[str, Chat] = {}
        """The chats by id, which is their profile's name, in the order they were started."""
        self._pending_emits: set[str] = set()
        self._profiles_path: Path | None = None
        self._conversations_dir: Path | None = None
        self._store: ConversationStore | None = None
        self._caches: dict[str, EntryCache] = {}
        """Per conversation id: the stored form of its entries."""
        self._names: dict[str, str] = {}
        """Per conversation id: the name last stored, to tell the lists when it changes."""
        self._generations = itertools.count(1)
        self._dirty: set[str] = set()
        self._pending_saves: set[str] = set()

    @property
    def profiles_path(self) -> Path:
        """Return the profiles file this state reads."""
        return self._profiles_path if self._profiles_path is not None else profiles_path()

    @property
    def store(self) -> ConversationStore:
        """Return the folder of stored conversations."""
        if self._store is None:
            self._store = ConversationStore(self._conversations_dir)
        return self._store

    def on_enable(self) -> None:
        """Add the own volume of every profile, so the Volumes editor shows where each agent starts.

        Also stores the conversations when the studio exits: it does not disable its states then.
        """
        atexit.register(self.flush)
        try:
            profiles = load_profiles(self.profiles_path)
        except ProfileError:
            return  # the Agents editor shows the problem
        for profile in profiles:
            if not profile.uses_own_volume:
                continue
            try:
                ensure_profile_volume(profile)
            except Exception:
                logger.exception("could not add the volume of agent profile %s", profile.name)

    def on_disable(self) -> None:
        """Store what changed, then kill every agent process; a reload must not leave one behind."""
        atexit.unregister(self.flush)
        self.flush()
        for chat in self.chats.values():
            chat.kill()

    # -- reading -------------------------------------------------------------

    def profiles(self) -> list[AgentProfile]:
        """Return the profiles in the profiles file.

        Raises:
            ProfileError: If the file is wrong.
        """
        return load_profiles(self.profiles_path)

    def profile(self, name: str) -> AgentProfile | None:
        """Return profile ``name`` from the file, or ``None``.

        Raises:
            ProfileError: If the file is wrong.
        """
        return next((p for p in self.profiles() if p.name == name), None)

    def chat(self, chat_id: str) -> Chat | None:
        """Return chat ``chat_id``, or ``None``."""
        return self.chats.get(chat_id)

    def visible_chats(self, principal: str | None, principals: Principals) -> list[Chat]:
        """Return the chats whose agent the session of ``principal`` may see, in start order.

        A chat that shows no conversation yet (the picker) is an admin's alone.
        """
        admin = resolve_tier(principal).satisfies(AccessTier.ADMIN)
        return [
            c
            for c in self.chats.values()
            if may_see(c.profile, principal, principals) and (admin or c.conversation is not None)
        ]

    def conversations(self, agent: str | None = None) -> Listing:
        """Return the stored conversations of ``agent`` (``None``: all), newest first.

        A conversation open in a chat is that chat's own object, so its name is current,
        and it is listed from its first prompt on, before its first write has landed
        (``ConversationsChanged`` comes as the write starts).
        """
        listing = self.store.list(agent)
        open_ones = {
            c.conversation.id: c.conversation
            for c in self.chats.values()
            if c.conversation is not None
            and c.conversation.said_anything
            and not self.store.deleted(c.conversation.id)
        }
        listed = {c.id for c in listing.conversations}
        listing.conversations = [open_ones.get(c.id, c) for c in listing.conversations]
        listing.conversations += [
            c for i, c in open_ones.items() if i not in listed and (agent is None or c.agent == agent)
        ]
        listing.conversations.sort(key=lambda c: c.updated_at, reverse=True)
        return listing

    def current_project(self) -> str | None:
        """Return the open project's folder, as conversations record it."""
        root = _project_root()
        return str(root) if root is not None else None

    # -- an admin's acts -------------------------------------------------------

    def open(self, name: str, *, by: str | None = None) -> Chat:
        """Open the chat of profile ``name``: the Agents editor's *Start*.

        A chat that exists is started as :meth:`start` does, or left on its picker. A
        new one starts a new conversation when the agent has none stored, and otherwise
        shows the picker, with no agent process until an admin picks.

        Raises:
            ProfileError: If the file is wrong.
            ChatRefused: If no profile has that name, or its principal is not in the roster.
        """
        chat = self.chats.get(name)
        if chat is not None:
            return chat if chat.conversation is None else self.start(name, by=by)
        if not self.store.list(name).conversations:
            return self.start(name, by=by, new=True)
        profile = self._startable(name)
        chat = self._make_chat(name, profile, None)
        self._notify(name)
        return chat

    def start(
        self, name: str, *, by: str | None = None, conversation: str | None = None, new: bool = False
    ) -> Chat:
        """Start the agent of profile ``name`` in its chat, made on first start.

        Args:
            name: The profile.
            by: Who starts it; ``None`` when authentication is off.
            conversation: Continue this stored conversation; a running agent on
                another one stops first.
            new: Start a new conversation; a running agent stops first.

        With neither, a chat whose agent is alive is returned as it is, and one that is
        not starts again on its conversation (a new one if it has none), taking up the
        profile's latest version from the file.

        Raises:
            ProfileError: If the file is wrong.
            ChatRefused: If no profile has that name, its principal is not in the roster,
                or the conversation is not one of its stored ones.
            ChatBusy: If the agent is starting.
        """
        chat = self.chats.get(name)
        current = chat.conversation if chat is not None else None
        switching = new or (conversation is not None and (current is None or current.id != conversation))
        if chat is not None and chat.alive and not switching:
            if self.profile(name) is None:
                raise ChatRefused(f"No agent profile is named {name!r}.")
            return chat
        profile = self._startable(name)
        target: Conversation | None = None
        if conversation is not None and switching:
            target = self.store.get(conversation)
            if target is None or target.agent != name:
                raise ChatRefused("That conversation is no longer stored.")
        if chat is None:
            chat = self._make_chat(name, profile, target)
            chat.start(by=by)
        else:
            chat.profile = profile
            chat.project_root = _project_root()
            if switching:
                chat.open(target, by=by)
            else:
                chat.start(by=by)
        self._notify(name)
        return chat

    def stop(self, chat_id: str) -> None:
        """Stop chat ``chat_id``'s agent; its chat stays, with its transcript."""
        chat = self.chats.get(chat_id)
        if chat is not None:
            chat.stop()

    def close(self, chat_id: str) -> None:
        """Stop chat ``chat_id``'s agent and drop the chat; its conversation stays stored."""
        if chat_id not in self.chats:
            return
        self._save(chat_id, sync=True)
        chat = self.chats.pop(chat_id)
        self._dirty.discard(chat_id)
        if chat.alive:
            chat.stop()
        chat.mute()
        self._notify(chat_id)

    def choose_model(self, chat_id: str, value: str, *, by: str | None = None) -> None:
        """Switch chat ``chat_id``'s agent to model ``value`` and remember it in its profile.

        The profile's ``model`` is asked for again each time the agent opens a session.

        Raises:
            ChatBusy: If the agent has no session open.
            KeyError: If there is no such chat, or its agent offers no such model.
            ProfileError: If the profiles file cannot be written; the agent switched anyway.
        """
        chat = self.chats[chat_id]
        chat.choose_model(value, by=by)
        profile = self.profile(chat.profile.name)
        if profile is not None and profile.model != value:
            self.save_profile(replace(profile, model=value))
        chat.profile = replace(chat.profile, model=value)

    def rename(self, conversation_id: str, title: str | None) -> None:
        """Give conversation ``conversation_id`` an admin's name; ``None`` or empty: the automatic one.

        Raises:
            HistoryError: If the name is not one line of at most 120 characters, or the
                conversation is no longer stored.
        """
        title = check_title(title)
        chat = self._chat_showing(conversation_id)
        if chat is not None and chat.conversation is not None:
            chat.conversation.title = title
            self._notify(chat.id)
            self._save(chat.id, sync=True)
            agent = chat.conversation.agent
        else:
            stored = self.store.get(conversation_id)
            if stored is None:
                raise HistoryError("That conversation is no longer stored.")
            stored.title = title
            self.store.write(EntryCache().to_dict(stored, stored.entries), next(self._generations))
            agent = stored.agent
        self._emit_conversations(agent)

    def delete_conversation(self, conversation_id: str) -> None:
        """Delete stored conversation ``conversation_id``, for everyone.

        A chat showing it stops its agent and goes back to the picker. The agent's own
        copy of the session (in the harness's data) stays.

        Raises:
            HistoryError: If the file cannot be removed.
        """
        chat = self._chat_showing(conversation_id)
        agent = chat.profile.name if chat is not None else None
        if chat is not None:
            self._dirty.discard(chat.id)
            chat.close_conversation()
        if agent is None:
            stored = self.store.get(conversation_id)
            agent = stored.agent if stored is not None else ""
        self.store.delete(conversation_id)
        self._caches.pop(conversation_id, None)
        self._names.pop(conversation_id, None)
        self._emit_conversations(agent)

    def conversation_count(self, name: str) -> int:
        """Return how many conversations of agent ``name`` are stored, in every project."""
        return len(self.conversations(name).conversations)

    def save_profile(self, profile: AgentProfile, *, new: bool = False) -> None:
        """Write ``profile`` into the profiles file and add its own volume if it uses it.

        A running agent keeps the version it started with until it starts again.

        Raises:
            ProfileError: If the profile is wrong, the file has an error, or ``new`` and
                the name is taken.
        """
        save_profile(profile, self.profiles_path, new=new)
        if profile.uses_own_volume:
            try:
                ensure_profile_volume(profile)
            except Exception:
                logger.exception("could not add the volume of agent profile %s", profile.name)
        self._emit_profiles()

    def delete_profile(self, name: str) -> None:
        """Remove profile ``name`` from the file, close its chat and delete its stored conversations.

        Its volume stays: the Volumes editor shows it, and its folder may hold the agent's work.

        Raises:
            ProfileError: If the file has an error.
        """
        delete_profile(name, self.profiles_path)
        self.close(name)
        try:
            self.store.delete_agent(name)
        except HistoryError:
            logger.exception("could not delete every conversation of agent profile %s", name)
        self._emit_conversations(name)
        self._emit_profiles()

    # -- storing -------------------------------------------------------------

    def flush(self) -> None:
        """Store every chat's conversation now, in this thread (exit, reload, tests)."""
        for chat_id in list(self.chats):
            self._save(chat_id, sync=True)
        self._dirty.clear()

    def _checkpoint(self, chat_id: str) -> None:
        """Store chat ``chat_id``'s conversation now: a turn ended, the agent stopped."""
        self._dirty.discard(chat_id)
        self._save(chat_id)

    def _save_due(self, chat_id: str) -> None:
        self._pending_saves.discard(chat_id)
        if chat_id in self._dirty:
            self._dirty.discard(chat_id)
            self._save(chat_id)

    def _save(self, chat_id: str, *, sync: bool = False) -> None:
        """Write chat ``chat_id``'s conversation, from its first prompt on.

        The file's content is built here, on the event loop, from each entry's stored
        form kept until it changes; the JSON is written in a worker thread unless ``sync``.
        """
        chat = self.chats.get(chat_id)
        conversation = chat.conversation if chat is not None else None
        if chat is None or conversation is None or not conversation.said_anything:
            return
        cache = self._caches.setdefault(conversation.id, EntryCache())
        data = cache.to_dict(conversation, list(chat.entries))
        generation = next(self._generations)
        loop = _running_loop()
        if sync or loop is None:
            self._write(data, generation)
        else:
            loop.run_in_executor(None, self._write, data, generation)
        name = conversation.name
        if self._names.get(conversation.id) != name:
            self._names[conversation.id] = name
            self._emit_conversations(conversation.agent)

    def _write(self, data: dict[str, Any], generation: int) -> None:
        try:
            self.store.write(data, generation)
        except HistoryError:
            logger.exception("could not store conversation %s", data.get("id"))

    def _chat_showing(self, conversation_id: str) -> Chat | None:
        return next(
            (
                c
                for c in self.chats.values()
                if c.conversation is not None and c.conversation.id == conversation_id
            ),
            None,
        )

    def _startable(self, name: str) -> AgentProfile:
        profile = self.profile(name)
        if profile is None:
            raise ChatRefused(f"No agent profile is named {name!r}.")
        problem = principal_problem(profile, read_principals())
        if problem is not None:
            raise ChatRefused(problem)
        return profile

    def _make_chat(self, name: str, profile: AgentProfile, conversation: Conversation | None) -> Chat:
        chat = Chat(
            name,
            profile,
            project_root=_project_root(),
            notify=self._notify,
            conversation=conversation,
            checkpoint=self._checkpoint,
        )
        self.chats[name] = chat
        return chat

    # -- signals -------------------------------------------------------------

    def _notify(self, chat_id: str) -> None:
        """Send ``ChatChanged`` for ``chat_id`` within 50 ms, once however many changes came.

        The change is stored within a second, once however many came.
        """
        loop = _running_loop()
        if chat_id in self.chats:
            self._dirty.add(chat_id)
            if loop is not None and chat_id not in self._pending_saves:
                self._pending_saves.add(chat_id)
                loop.call_later(_SAVE_DELAY_S, self._save_due, chat_id)
        if chat_id in self._pending_emits:
            return
        if loop is None:
            self._emit(chat_id)
            return
        self._pending_emits.add(chat_id)
        loop.call_later(_EMIT_INTERVAL_S, self._emit, chat_id)

    def _emit_conversations(self, agent: str) -> None:
        if hasattr(self, "_dispatcher"):
            self._signal_emit(ConversationsChanged(agent=agent))

    def _emit_profiles(self) -> None:
        if hasattr(self, "_dispatcher"):
            self._signal_emit(ProfilesChanged())

    def _emit(self, chat_id: str) -> None:
        self._pending_emits.discard(chat_id)
        # Only a container-built state has a dispatcher; a state built alone (tests) stays silent.
        if hasattr(self, "_dispatcher"):
            self._signal_emit(ChatChanged(chat_id=chat_id))


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _project_root() -> Path | None:
    try:
        return Path(get_workspace_root())
    except RuntimeError:
        return None
