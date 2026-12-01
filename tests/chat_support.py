"""Helpers for the chat tests: the scripted agent's profile and waiting on a chat."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from haybale_agents.chat.profiles import AgentProfile
from haybale_agents.chat.session import Chat

AGENT = Path(__file__).parent / "fixtures" / "scripted_agent.py"


def scripted_profile(**changes: object) -> AgentProfile:
    """Return a profile that starts the scripted agent with this interpreter."""
    fields: dict[str, object] = {
        "name": "scripted",
        "label": "Scripted",
        "command": (sys.executable, str(AGENT)),
        "principal": "chat-test",
        "env": ("SCRIPTED_SECRET",),
    }
    fields.update(changes)
    return AgentProfile(**fields)  # type: ignore[arg-type]


def make_chat(
    project_root: Path | None, *, check_bridge: bool = False, **changes: object
) -> tuple[Chat, list[str]]:
    """Return a chat with the scripted agent, and the list its notifications go to.

    The bridge check is off unless asked for: it runs the real bridge's ``--help``,
    which costs a second per start (the state and editor tests keep it on).
    """
    seen: list[str] = []
    chat = Chat(
        "test",
        scripted_profile(**changes),
        project_root=project_root,
        notify=seen.append,
        check_bridge=check_bridge,
    )
    return chat, seen


async def until(predicate: Callable[[], bool], timeout: float = 20.0) -> None:
    """Wait until ``predicate()`` holds; fail after ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for the chat")
        await asyncio.sleep(0.02)


def last_text(chat: Chat, kind: str = "agent") -> str:
    """Return the text of the chat's last entry of ``kind``."""
    for entry in reversed(chat.entries):
        if entry.kind == kind:
            return getattr(entry, "text", "")
    return ""


def process_gone(pid: int) -> bool:
    """Return whether no process ``pid`` runs; on Linux a zombie counts as gone."""
    if Path("/proc/self/stat").exists():
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].startswith("Z")
        except (FileNotFoundError, ProcessLookupError):  # reaped before, or while, it was read
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


class FakeRoster:
    """An access provider for the tests: users' and agent principals' tiers, read live."""

    def __init__(self, users: dict[str, str], agents: dict[str, str]) -> None:
        from haywire.api.workbench import AccessTier

        self.users = {name: AccessTier(tier) for name, tier in users.items()}
        self.agents = {name: AccessTier(tier) for name, tier in agents.items()}

    def tier(self, principal: str | None) -> object:
        from haywire.api.workbench import AccessTier

        found = self.users.get(principal or "") or self.agents.get(principal or "")
        return found if found is not None else AccessTier.VIEW

    def agent_principals(self) -> list[object]:
        from haywire.api.workbench import AgentPrincipal

        return [AgentPrincipal(name=n, tier=t) for n, t in sorted(self.agents.items())]


def scripted_profile_toml(name: str, principal: str, **extra: str) -> str:
    """Return a ``[agents.<name>]`` table that starts the scripted agent."""
    extra.setdefault("label", f'"{name.capitalize()}"')
    lines = [
        f"[agents.{name}]",
        f"command = [{sys.executable!r}, {str(AGENT)!r}]",
        f'principal = "{principal}"',
    ]
    lines += [f"{key} = {value}" for key, value in extra.items()]
    return "\n".join(lines) + "\n\n"
