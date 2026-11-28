"""ChatState — the studio's chats with agents, each with its own agent process."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from haybale_agents.chat.profiles import AgentProfile, ProfileError, load_profiles, profiles_path
from haybale_agents.chat.session import Chat, ensure_profile_volume
from haybale_agents.chat.signals import ChatChanged
from haywire.api import get_workspace_root
from haywire.api.workbench import AppState, state

logger = logging.getLogger(__name__)

SHARED_CHAT = "shared"
"""The id of the one chat every admin shares, until chats can be opened per tab."""

_EMIT_INTERVAL_S = 0.05


@state(
    label="Chat",
    description="The chats with agents: each agent process, its session and its transcript",
)
class ChatState(AppState):
    """Holds every chat by id; each chat owns one agent process, started from a profile.

    Nothing here belongs to a browser session: a chat lives as long as the studio
    (or until the library reloads), and every session that may see it reads the same
    transcript. For now there is one chat, shared by everyone, for the one profile
    in the profiles file.

    ```python
    chat = state.shared_chat()  # None while the profiles file holds no profile
    chat.start(by="admin")
    chat.send("List the open graphs", by="admin")
    chat.answer(entry_id, option_id, by="admin")  # a permission card
    chat.cancel()
    ```
    """

    def __init__(self) -> None:
        super().__init__()
        self.chats: dict[str, Chat] = {}
        self._pending_emits: set[str] = set()
        self._profiles_path: Path | None = None

    @property
    def profiles_path(self) -> Path:
        """Return the profiles file this state reads."""
        return self._profiles_path if self._profiles_path is not None else profiles_path()

    def on_enable(self) -> None:
        """Add the volume of every profile, so the Volumes editor shows where each agent starts."""
        try:
            profiles = load_profiles(self.profiles_path)
        except ProfileError:
            return  # the chat shows the problem
        for profile in profiles:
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

    def chat(self, chat_id: str) -> Chat | None:
        """Return chat ``chat_id``, or ``None``."""
        return self.chats.get(chat_id)

    def shared_chat(self) -> Chat | None:
        """Return the one shared chat, made on first use; ``None`` while no profile exists.

        A chat that is not running takes up the profile's latest version from the file.

        Raises:
            ProfileError: If the file is wrong, or holds more than one profile.
        """
        profiles = self.profiles()
        if not profiles:
            return self.chats.get(SHARED_CHAT)
        if len(profiles) > 1:
            names = ", ".join(p.name for p in profiles)
            raise ProfileError(
                f"This version runs one agent profile; the file holds {len(profiles)}: {names}."
            )
        profile = profiles[0]
        chat = self.chats.get(SHARED_CHAT)
        if chat is None:
            chat = Chat(SHARED_CHAT, profile, project_root=_project_root(), notify=self._notify)
            self.chats[SHARED_CHAT] = chat
        elif not chat.alive and chat.profile != profile:
            chat.profile = profile
        if not chat.alive:
            chat.project_root = _project_root()
        return chat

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
