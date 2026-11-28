"""Agent profiles: which harness the studio starts, and as which agent principal.

An admin writes them by hand into ``~/.haywire/db/haybale_agents/profiles.toml``, a
per-user file, never into a setting a workspace can override (a cloned project must
not be able to set a command line the studio runs)::

    [agents.opencode]
    label = "OpenCode"
    command = ["opencode", "acp"]
    principal = "chat-opencode"   # a roster agent principal
    env = ["OPENCODE_CONFIG"]     # names of variables passed through from the studio

The agent starts in its own volume, ``haybale-agents:volume:<name>``.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from haywire.api import library_storage_dir

PROFILES_FILENAME = "profiles.toml"

LIBRARY_ID = "haybale-agents"

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_KEYS = {"label", "command", "principal", "env"}


class ProfileError(ValueError):
    """The profiles file cannot be read, or a profile in it is incomplete or wrong."""


@dataclass(frozen=True)
class AgentProfile:
    """One agent the studio can start."""

    name: str
    """The profile's key in the file; also names its volume."""
    label: str
    command: tuple[str, ...]
    """The harness command line; the first item is looked up on ``PATH``."""
    principal: str
    """The roster agent principal the Farmhand bridge connects as."""
    env: tuple[str, ...] = ()
    """Names of environment variables passed from the studio's environment to the agent."""

    @property
    def volume(self) -> str:
        """Return the key of the volume the agent starts in."""
        return volume_key(self.name)


def volume_key(name: str) -> str:
    """Return the key of profile ``name``'s own volume."""
    return f"{LIBRARY_ID}:volume:{name}"


def profiles_path() -> Path:
    """Return where the profiles file lives (the file need not exist)."""
    return library_storage_dir(__name__) / PROFILES_FILENAME


def load_profiles(path: Path | None = None) -> list[AgentProfile]:
    """Return the profiles in ``path`` (default: :func:`profiles_path`), in file order.

    A missing file holds no profiles.

    Raises:
        ProfileError: If the file is not valid TOML, or a profile is incomplete or wrong.
    """
    path = path if path is not None else profiles_path()
    if not path.is_file():
        return []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ProfileError(f"{path}: {exc}") from exc
    unknown = sorted(set(data) - {"agents"})
    if unknown:
        raise ProfileError(f"{path}: unknown top-level keys {', '.join(unknown)}; expected [agents.<name>]")
    agents = data.get("agents", {})
    if not isinstance(agents, dict):
        raise ProfileError(f"{path}: 'agents' must be a table of [agents.<name>] tables")
    return [_profile(name, table) for name, table in agents.items()]


def _profile(name: str, table: object) -> AgentProfile:
    where = f"[agents.{name}]"
    if not _NAME_RE.match(name):
        raise ProfileError(f"{where}: the name must be lower case letters, digits, '-' or '_'")
    if not isinstance(table, dict):
        raise ProfileError(f"{where} must be a table")
    unknown = sorted(set(table) - _KEYS)
    if unknown:
        raise ProfileError(f"{where}: unknown keys {', '.join(unknown)}")
    command = table.get("command")
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(part, str) and part for part in command)
    ):
        raise ProfileError(f"{where}: 'command' must be a non-empty list of strings")
    principal = table.get("principal")
    if not isinstance(principal, str) or not principal.strip():
        raise ProfileError(f"{where}: 'principal' must name a roster agent principal")
    env = table.get("env", [])
    if not isinstance(env, list) or not all(isinstance(item, str) and _ENV_RE.match(item) for item in env):
        raise ProfileError(f"{where}: 'env' must be a list of environment variable names")
    label = table.get("label", name)
    if not isinstance(label, str) or not label.strip():
        raise ProfileError(f"{where}: 'label' must be a non-empty string")
    return AgentProfile(
        name=name, label=label, command=tuple(command), principal=principal.strip(), env=tuple(env)
    )
