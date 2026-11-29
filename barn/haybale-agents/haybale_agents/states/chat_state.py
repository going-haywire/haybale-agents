"""ChatState — the studio's chats with agents, each with its own agent process."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from haybale_agents.chat.access import Principals, may_see, principal_problem, read_principals
from haybale_agents.chat.profiles import (
    AgentProfile,
    ProfileError,
    delete_profile,
    load_profiles,
    profiles_path,
    save_profile,
)
from haybale_agents.chat.session import Chat, ensure_profile_volume
from haybale_agents.chat.signals import ChatChanged, ProfilesChanged
from haywire.api import get_workspace_root
from haywire.api.workbench import AppState, state

logger = logging.getLogger(__name__)

_EMIT_INTERVAL_S = 0.05


class ChatRefused(RuntimeError):
    """A chat cannot start: its profile is gone, or its principal is not in the roster."""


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

    ```python
    chat = state.start("opencode", by="admin")  # ChatRefused if it may not start
    chat.send("List the open graphs", by="ada")
    state.visible_chats("ada", read_principals())
    state.close("opencode")
    ```
    """

    def __init__(self) -> None:
        super().__init__()
        self.chats: dict[str, Chat] = {}
        """The chats by id, which is their profile's name, in the order they were started."""
        self._pending_emits: set[str] = set()
        self._profiles_path: Path | None = None

    @property
    def profiles_path(self) -> Path:
        """Return the profiles file this state reads."""
        return self._profiles_path if self._profiles_path is not None else profiles_path()

    def on_enable(self) -> None:
        """Add the own volume of every profile, so the Volumes editor shows where each agent starts."""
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
        """Kill every agent process; a reload of the library must not leave one behind."""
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
        """Return the chats whose agent the session of ``principal`` may see, in start order."""
        return [c for c in self.chats.values() if may_see(c.profile, principal, principals)]

    # -- an admin's acts -------------------------------------------------------

    def start(self, name: str, *, by: str | None = None) -> Chat:
        """Start the agent of profile ``name`` in its chat, made on first start.

        A chat whose agent is alive is returned as it is. One that is not takes up the
        profile's latest version from the file and keeps its transcript.

        Raises:
            ProfileError: If the file is wrong.
            ChatRefused: If no profile has that name, or its principal is not in the roster.
        """
        profile = self.profile(name)
        if profile is None:
            raise ChatRefused(f"No agent profile is named {name!r}.")
        chat = self.chats.get(name)
        if chat is not None and chat.alive:
            return chat
        problem = principal_problem(profile, read_principals())
        if problem is not None:
            raise ChatRefused(problem)
        if chat is None:
            chat = Chat(name, profile, project_root=_project_root(), notify=self._notify)
            self.chats[name] = chat
        else:
            chat.profile = profile
            chat.project_root = _project_root()
        chat.start(by=by)
        self._notify(name)
        return chat

    def stop(self, chat_id: str) -> None:
        """Stop chat ``chat_id``'s agent; its chat stays, with its transcript."""
        chat = self.chats.get(chat_id)
        if chat is not None:
            chat.stop()

    def close(self, chat_id: str) -> None:
        """Stop chat ``chat_id``'s agent and drop the chat, transcript included."""
        chat = self.chats.pop(chat_id, None)
        if chat is None:
            return
        if chat.alive:
            chat.stop()
        chat.mute()
        self._notify(chat_id)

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
        """Remove profile ``name`` from the file and close its chat.

        Its volume stays: the Volumes editor shows it, and its folder may hold the agent's work.

        Raises:
            ProfileError: If the file has an error.
        """
        delete_profile(name, self.profiles_path)
        self.close(name)
        self._emit_profiles()

    # -- signals -------------------------------------------------------------

    def _notify(self, chat_id: str) -> None:
        """Send ``ChatChanged`` for ``chat_id`` within 50 ms, once however many changes came."""
        if chat_id in self._pending_emits:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._emit(chat_id)
            return
        self._pending_emits.add(chat_id)
        loop.call_later(_EMIT_INTERVAL_S, self._emit, chat_id)

    def _emit_profiles(self) -> None:
        if hasattr(self, "_dispatcher"):
            self._signal_emit(ProfilesChanged())

    def _emit(self, chat_id: str) -> None:
        self._pending_emits.discard(chat_id)
        # Only a container-built state has a dispatcher; a state built alone (tests) stays silent.
        if hasattr(self, "_dispatcher"):
            self._signal_emit(ChatChanged(chat_id=chat_id))


def _project_root() -> Path | None:
    try:
        return Path(get_workspace_root())
    except RuntimeError:
        return None
