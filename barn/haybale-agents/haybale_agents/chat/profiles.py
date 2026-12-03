"""Agent profiles: which harness the studio starts, as which agent principal, and where.

An admin makes them in the Agents editor, which writes
``~/.haywire/db/haybale_agents/profiles.toml``: a per-user file, never a setting a
workspace can override (a cloned project must not be able to set a command line the
studio runs). The file can also be written by hand; the editor keeps its comments::

    [agents.opencode]
    label = "OpenCode"
    command = ["opencode", "acp"]
    principal = "chat-opencode"   # a roster agent principal
    env = ["OPENCODE_CONFIG"]     # names of variables passed through from the studio
    volume = "haywire-core:volume:project"  # left out: the agent's own folder
    own_tools = "locked"          # open (default) / locked / sandboxed
    recipe = "opencode"           # Haywire's lock for this harness (chat.recipes)
    local_only = true             # only sessions on the studio's machine may write (default)
    model_runs = "provider"       # local (this machine) / provider (a provider's servers)
    model_by = "OpenCode Zen"     # who runs it, in words
    model = "opencode/big-pickle" # the model the chat chose last, as the agent names it

Without ``volume`` the agent starts in its own folder, ``~/.haywire/db/haybale_agents/
volumes/<name>`` (:func:`own_folder`): a plain folder of the library's, made when the
agent starts, and no volume unless an admin makes one for it (``chat.volumes``). There,
``own_tools = "locked"`` (or ``"sandboxed"``) with a ``recipe`` turns the harness's own
tools off (``chat.recipes``); without a recipe it is the admin's declaration. In a
volume the folder decides what the harness may do, and the agent counts as having its
own tools open.
``model_runs`` and ``model_by`` are the admin's declaration of where the agent's model
runs (*Find agents* fills them in); left out, the profile does not say. ``model`` is the
model an admin last chose in the chat, by the agent's own value for it; the chat asks
the agent for it each time a session opens. Left out, the agent uses its own default.

The same file holds the LLM endpoints, ``[endpoints.<name>]`` (``llm.endpoints``). Agents
and endpoints share one name space, and no agent may pass an endpoint's key variable
through (``env``): a file that breaks either rule has an error.
"""

from __future__ import annotations

import os
import re
import threading
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomlkit

from haywire.api import library_storage_dir

PROFILES_FILENAME = "profiles.toml"

LIBRARY_ID = "haybale-agents"

PROJECT_VOLUME = "haywire-core:volume:project"
"""The volume that is the open project's folder."""

OPEN = "open"
LOCKED = "locked"
SANDBOXED = "sandboxed"
OWN_TOOLS = (OPEN, LOCKED, SANDBOXED)
"""What the admin declares about the harness's own tools (shell, files, web)."""

LOCAL_MODEL = "local"
PROVIDER_MODEL = "provider"
MODEL_RUNS = (LOCAL_MODEL, PROVIDER_MODEL)
"""Where the agent's model runs: this machine, or a provider's servers."""

MODEL_BY_MAX = 120
MODEL_MAX = 200

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VOLUME_RE = re.compile(r"^[^:\s]+:volume:[^\s]+$")
_KEYS = {
    "label",
    "command",
    "principal",
    "env",
    "volume",
    "own_tools",
    "local_only",
    "model_runs",
    "model_by",
    "recipe",
    "model",
}

WRITE_LOCK = threading.Lock()
"""Held while the profiles file is read for a change and written."""


class ProfileError(ValueError):
    """The profiles file cannot be read or written, or a profile in it is incomplete or wrong."""


@dataclass(frozen=True)
class AgentProfile:
    """One agent the studio can start."""

    name: str
    """The profile's key in the file; also names its own folder."""
    label: str
    command: tuple[str, ...]
    """The harness command line; the first item is looked up on ``PATH``."""
    principal: str
    """The roster agent principal the Farmhand bridge connects as."""
    env: tuple[str, ...] = ()
    """Names of environment variables passed from the studio's environment to the agent."""
    volume_key: str | None = None
    """The volume the agent starts in; ``None`` for its own folder."""
    own_tools: str = OPEN
    """``open``, ``locked`` or ``sandboxed``: the admin's declaration about the harness's tools."""
    local_only: bool = True
    """Only sessions on the studio's machine may write to the agent."""
    model_runs: str | None = None
    """``local`` or ``provider``: where the admin says the model runs; ``None`` when not said."""
    model_by: str = ""
    """Who runs the model, in words (``Ollama (localhost:11434)``, ``Anthropic``)."""
    recipe: str | None = None
    """The harness id of Haywire's recipe that locks its own tools (``chat.recipes``); ``None``: none."""
    model: str | None = None
    """The model the chat asks the agent for, by the agent's value for it; ``None``: its default."""

    @property
    def uses_own_folder(self) -> bool:
        """Return whether the agent starts in its own folder, not in a volume."""
        return self.volume_key is None

    @property
    def tools_open(self) -> bool:
        """Return whether the harness counts as keeping its own tools (then at least ``edit``).

        Outside its own folder the starting folder decides what the harness may do, which
        Haywire cannot see, so it counts as open whatever ``own_tools`` says.
        """
        return self.own_tools == OPEN or not self.uses_own_folder


def own_folder(name: str) -> Path:
    """Return the folder agent ``name`` starts in when its profile names no volume."""
    return library_storage_dir(__name__) / "volumes" / name


def volume_key(name: str) -> str:
    """Return the key earlier versions gave profile ``name``'s own folder as a volume.

    A profile that names it starts in its own folder.
    """
    return f"{LIBRARY_ID}:volume:{name}"


def profiles_path() -> Path:
    """Return where the profiles file lives (the file need not exist)."""
    return library_storage_dir(__name__) / PROFILES_FILENAME


def load_profiles(path: Path | None = None) -> list[AgentProfile]:
    """Return the profiles in ``path`` (default: :func:`profiles_path`), in file order.

    A missing file holds no profiles. The file's LLM endpoints (``llm.endpoints``) are
    not profiles of agents, and are left out.

    Raises:
        ProfileError: If the file is not valid TOML, or a profile is incomplete or wrong.
    """
    path = path if path is not None else profiles_path()
    return agents_from(load_data(path), path)


def load_data(path: Path) -> dict[str, Any]:
    """Return the parsed file at ``path``; a missing file is empty.

    Raises:
        ProfileError: If the file cannot be read, is not valid TOML, or has an unknown top-level key.
    """
    if not path.is_file():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ProfileError(f"{path}: {exc}") from exc
    unknown = sorted(set(data) - {"agents", "endpoints"})
    if unknown:
        raise ProfileError(
            f"{path}: unknown top-level keys {', '.join(unknown)}; expected [agents.<name>] "
            "or [endpoints.<name>]"
        )
    return data


def agents_from(data: dict[str, Any], where: object) -> list[AgentProfile]:
    """Return the agent profiles of the parsed file ``data``, checked against its endpoints.

    An agent may not take an endpoint's name (one name space), nor pass an endpoint's key
    variable through to its process.

    Raises:
        ProfileError: If a profile is incomplete or wrong.
    """
    agents = data.get("agents", {})
    if not isinstance(agents, dict):
        raise ProfileError(f"{where}: 'agents' must be a table of [agents.<name>] tables")
    found = [_profile(name, table) for name, table in agents.items()]
    endpoints = data.get("endpoints", {})
    if isinstance(endpoints, dict):
        keys = {
            table["key_env"]: name
            for name, table in endpoints.items()
            if isinstance(table, dict) and isinstance(table.get("key_env"), str)
        }
        for profile in found:
            if profile.name in endpoints:
                raise ProfileError(
                    f"{where}: [agents.{profile.name}] and [endpoints.{profile.name}] share a name; "
                    "agents and LLM endpoints need names of their own"
                )
            for variable in profile.env:
                if variable in keys:
                    raise ProfileError(
                        f"{where}: [agents.{profile.name}] passes {variable} through, the key of "
                        f"the LLM endpoint {keys[variable]!r}; an agent never gets an endpoint's key"
                    )
    return found


def check_profile(profile: AgentProfile) -> None:
    """Check ``profile`` as the file's reader would.

    Raises:
        ProfileError: If a field is wrong.
    """
    _profile(profile.name, _table(profile))


def save_profile(profile: AgentProfile, path: Path | None = None, *, new: bool = False) -> None:
    """Write ``profile`` into the file, replacing the profile of the same name.

    Everything else in the file stays as it was, comments included.

    Args:
        profile: The profile to write.
        path: The file (default: :func:`profiles_path`).
        new: Refuse when a profile of that name exists already.

    Raises:
        ProfileError: If the profile is wrong, the file has an error, or ``new`` and the
            name is taken.
    """
    check_profile(profile)
    path = path if path is not None else profiles_path()
    with WRITE_LOCK:
        doc = read_doc(path)
        agents = doc.get("agents")
        if agents is None:
            agents = tomlkit.table(is_super_table=True)
            doc["agents"] = agents
        if new and profile.name in agents:
            raise ProfileError(f"A profile named {profile.name!r} exists already.")
        table = agents.get(profile.name)
        if table is None:
            table = tomlkit.table()
            agents[profile.name] = table
        values = _table(profile)
        for key in list(table):
            if key not in values:
                del table[key]
        for key, value in values.items():
            if table.get(key) != value:
                table[key] = value
        replace_checked(path, doc)


def delete_profile(name: str, path: Path | None = None) -> bool:
    """Remove profile ``name`` from the file; return whether it was there.

    Raises:
        ProfileError: If the file has an error.
    """
    path = path if path is not None else profiles_path()
    with WRITE_LOCK:
        doc = read_doc(path)
        agents = doc.get("agents")
        if agents is None or name not in agents:
            return False
        del agents[name]
        replace_checked(path, doc)
        return True


def read_doc(path: Path) -> Any:
    """Return the file as a tomlkit document, refusing a file that has an error."""
    check_data(
        load_data(path), path
    )  # never write over a file with an error: the admin's text would be lost
    if not path.is_file():
        return tomlkit.document()
    try:
        return tomlkit.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomlkit.exceptions.ParseError) as exc:
        raise ProfileError(f"{path}: {exc}") from exc


def check_data(data: dict[str, Any], where: object) -> None:
    """Check the whole parsed file: its agents and its LLM endpoints.

    Raises:
        ProfileError: If anything in it is wrong.
    """
    from haybale_agents.llm.endpoints import endpoints_from  # the endpoints build on this module

    agents_from(data, where)
    endpoints_from(data, where)


def replace_checked(path: Path, doc: Any) -> None:
    """Write ``doc`` over ``path`` once the whole file it makes is checked.

    Raises:
        ProfileError: If the new file would have an error; the file stays as it was.
    """
    text = tomlkit.dumps(doc)
    check_data(tomllib.loads(text), path)
    _replace_file(path, text)


def _replace_file(path: Path, text: str) -> None:
    """Write ``text`` to a temporary file next to ``path``, then rename it over it."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    except OSError as exc:
        raise ProfileError(f"{path}: {exc}") from exc


def _table(profile: AgentProfile) -> dict[str, Any]:
    """Return the file's table for ``profile``; defaults are left out, except ``local_only``."""
    table: dict[str, Any] = {
        "label": profile.label,
        "command": list(profile.command),
        "principal": profile.principal,
    }
    if profile.env:
        table["env"] = list(profile.env)
    if profile.volume_key is not None:
        table["volume"] = profile.volume_key
    if profile.own_tools != OPEN:
        table["own_tools"] = profile.own_tools
    # Written even at its default: whether a remote session may write is worth reading in the file.
    table["local_only"] = profile.local_only
    if profile.model_runs is not None:
        table["model_runs"] = profile.model_runs
    if profile.model_by:
        table["model_by"] = profile.model_by
    if profile.recipe is not None:
        table["recipe"] = profile.recipe
    if profile.model is not None:
        table["model"] = profile.model
    return table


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
    volume = table.get("volume")
    if volume is not None and (not isinstance(volume, str) or not _VOLUME_RE.match(volume)):
        raise ProfileError(f"{where}: 'volume' must be a volume key such as {PROJECT_VOLUME!r}")
    own_tools = table.get("own_tools", OPEN)
    if own_tools not in OWN_TOOLS:
        raise ProfileError(f"{where}: 'own_tools' must be one of {', '.join(OWN_TOOLS)}")
    local_only = table.get("local_only", True)
    if not isinstance(local_only, bool):
        raise ProfileError(f"{where}: 'local_only' must be true or false")
    model_runs = table.get("model_runs")
    if model_runs is not None and model_runs not in MODEL_RUNS:
        raise ProfileError(f"{where}: 'model_runs' must be one of {', '.join(MODEL_RUNS)}")
    model_by = table.get("model_by", "")
    if not isinstance(model_by, str) or len(model_by) > MODEL_BY_MAX or "\n" in model_by:
        raise ProfileError(f"{where}: 'model_by' must be one line of at most {MODEL_BY_MAX} characters")
    recipe = table.get("recipe")
    if recipe is not None:
        from haybale_agents.chat.recipes import RECIPES  # the recipes build on this module

        if not isinstance(recipe, str) or recipe not in RECIPES:
            raise ProfileError(f"{where}: 'recipe' must be one of {', '.join(RECIPES)}")
        applies = own_tools != OPEN and (volume is None or volume == volume_key(name))
        reserved = sorted(set(env) & set(RECIPES[recipe].env_names)) if applies else []
        if reserved:
            raise ProfileError(
                f"{where}: the {RECIPES[recipe].label} recipe sets {', '.join(reserved)} itself; "
                "the profile cannot pass it through"
            )
    model = table.get("model")
    if model is not None and (
        not isinstance(model, str) or not model.strip() or len(model) > MODEL_MAX or "\n" in model
    ):
        raise ProfileError(f"{where}: 'model' must be one line of at most {MODEL_MAX} characters")
    return AgentProfile(
        name=name,
        label=label.strip(),
        command=tuple(command),
        principal=principal.strip(),
        env=tuple(env),
        volume_key=None if volume is None or volume == volume_key(name) else volume,
        own_tools=own_tools,
        local_only=local_only,
        model_runs=model_runs,
        model_by=model_by.strip(),
        recipe=recipe,
        model=model.strip() if model is not None else None,
    )
