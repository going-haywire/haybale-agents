"""Agent profiles: which program the studio starts, as which agent principal, and where.

An admin makes them in the Agents editor, which writes
``~/.haywire/db/haybale_agents/profiles.toml``: a per-user file, never a setting a
workspace can override (a cloned project must not be able to set a command line the
studio runs). The file can also be written by hand; the editor keeps its comments::

    [agents.opencode]
    label = "OpenCode"
    program = "opencode"          # a program Haywire has a recipe for (chat.recipes)
    sandboxed = true              # false: Open; then volume = … may name where it starts
    principal = "chat-opencode"   # a roster agent principal
    env = ["OPENROUTER_API_KEY"]  # names of variables passed through from the studio
    local_only = true             # only sessions on the studio's machine may write (default)
    model = "opencode/big-pickle" # the model the chat chose last, as the agent names it

    [agents.gemini]
    label = "Gemini CLI"
    command = ["gemini", "--acp"] # another program: always Open
    principal = "chat-gemini"

**A program Haywire has a recipe for** (``program``): Haywire knows its command, so the
command and the sandbox cannot disagree. One installed outside ``PATH`` gets ``path``, the
executable to run in place of the command's first item; the arguments stay Haywire's.
*Sandboxed* (the default) starts it in its own folder with the recipe, which turns its own
shell, file and web tools off. *Open* (``sandboxed = false``) keeps its own tools, as its
settings allow, and may start in a volume (``volume``).

**Another program** (``command``) is always Open: Haywire does not restrict it, and
``sandboxed = true`` is an error.

Without ``volume`` the agent starts in its own folder, ``~/.haywire/db/haybale_agents/
volumes/<name>`` (:func:`own_folder`): a plain folder of the library's, made when the
agent starts, and no volume unless an admin makes one for it (``chat.volumes``).
``model`` is the model an admin last chose in the chat, by the agent's own value for it;
the chat asks the agent for it each time a session opens. Left out, the agent uses its
own default.

A file in the format before this one (``recipe``, ``own_tools``, ``model_runs``,
``model_by``) is refused, with a message that says what to change.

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

SANDBOXED = "sandboxed"
OPEN = "open"
"""The two words for what an agent may do with its own tools (shell, files, web)."""

MODEL_MAX = 200

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VOLUME_RE = re.compile(r"^[^:\s]+:volume:[^\s]+$")
_KEYS = {
    "label",
    "program",
    "sandboxed",
    "path",
    "command",
    "principal",
    "env",
    "volume",
    "local_only",
    "model",
}
_OLD_KEYS = {"recipe", "own_tools", "model_runs", "model_by"}
"""Keys of the format before ``program`` and ``sandboxed``; a file that has one is refused."""

WRITE_LOCK = threading.Lock()
"""Held while the profiles file is read for a change and written."""


class ProfileError(ValueError):
    """The profiles file cannot be read or written, or a profile in it is incomplete or wrong."""


@dataclass(frozen=True)
class AgentProfile:
    """One agent the studio can start: a program Haywire has a recipe for, or another program."""

    name: str
    """The profile's key in the file; also names its own folder."""
    label: str
    principal: str
    """The roster agent principal the Farmhand bridge connects as."""
    program: str | None = None
    """The id of the program's recipe (``chat.recipes``); ``None`` for another program."""
    sandboxed: bool = False
    """Sandboxed (the recipe turns its own tools off) or Open. Only a ``program`` can be sandboxed.

    The file's default is ``true`` for a program; here it is ``False``, the safe side for
    who may see the agent.
    """
    path: str | None = None
    """A program's executable, when it is installed outside ``PATH``; the arguments stay the recipe's."""
    command: tuple[str, ...] = ()
    """Another program's command line; empty for a ``program``."""
    env: tuple[str, ...] = ()
    """Names of environment variables passed from the studio's environment to the agent."""
    volume_key: str | None = None
    """The volume an Open agent starts in; ``None`` for its own folder."""
    local_only: bool = True
    """Only sessions on the studio's machine may write to the agent."""
    model: str | None = None
    """The model the chat asks the agent for, by the agent's value for it; ``None``: its default."""

    @property
    def argv(self) -> tuple[str, ...]:
        """Return the command line the studio runs; its first item is looked up on ``PATH``.

        A program's is its recipe's, with ``path`` in place of the executable.
        """
        if self.program is None:
            return self.command
        from haybale_agents.chat.recipes import RECIPES  # the recipes build on this module

        recipe = RECIPES.get(self.program)
        if recipe is None:
            return ()
        return (self.path or recipe.command[0], *recipe.command[1:])

    @property
    def uses_own_folder(self) -> bool:
        """Return whether the agent starts in its own folder, not in a volume."""
        return self.volume_key is None

    @property
    def tools_open(self) -> bool:
        """Return whether the agent keeps its own tools: it is Open, so needs an ``admin`` principal."""
        return not self.sandboxed

    @property
    def mode(self) -> str:
        """Return ``sandboxed`` or ``open``."""
        return SANDBOXED if self.sandboxed else OPEN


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
    """Return the file's table for ``profile``; defaults are left out, except ``sandboxed`` and ``local_only``."""
    table: dict[str, Any] = {"label": profile.label}
    if profile.program is not None:
        table["program"] = profile.program
    # Written even at its default: whether the agent is sandboxed is worth reading in the file.
    table["sandboxed"] = profile.sandboxed
    if profile.path is not None:
        table["path"] = profile.path
    if profile.program is None:
        table["command"] = list(profile.command)
    table["principal"] = profile.principal
    if profile.env:
        table["env"] = list(profile.env)
    if profile.volume_key is not None:
        table["volume"] = profile.volume_key
    # Written even at its default: whether a remote session may write is worth reading in the file.
    table["local_only"] = profile.local_only
    if profile.model is not None:
        table["model"] = profile.model
    return table


def old_format(name: str, table: dict[str, Any]) -> str | None:
    """Return what to change in ``[agents.<name>]`` when it has a key of the old format, else ``None``."""
    old = sorted(set(table) & _OLD_KEYS)
    if not old:
        return None
    from haybale_agents.chat.recipes import RECIPES  # the recipes build on this module

    steps: list[str] = []
    recipe = RECIPES.get(table["recipe"]) if isinstance(table.get("recipe"), str) else None
    own_tools = table.get("own_tools", OPEN)
    volume = table.get("volume")
    if recipe is not None:
        sandboxed = own_tools != OPEN and (volume is None or volume == volume_key(name))
        steps.append(
            f'replace recipe and own_tools with program = "{recipe.id}" and '
            f"sandboxed = {'true' if sandboxed else 'false'}"
        )
        command = table.get("command")
        if isinstance(command, list) and command:
            steps.append("remove command: Haywire knows the program's command")
            first = command[0]
            if isinstance(first, str) and first != recipe.command[0]:
                steps.append(f'add path = "{first}" if that is where {recipe.label} is installed')
    else:
        if "recipe" in table:
            steps.append(
                f"remove recipe: it must be a program Haywire has a recipe for ({', '.join(RECIPES)}), "
                "given as program = …"
            )
        if "own_tools" in table:
            steps.append("remove own_tools: an agent with a command of its own is Open")
    if "model_runs" in table or "model_by" in table:
        steps.append("remove model_runs and model_by: they had no function")
    return (
        f"[agents.{name}] is in the old format of profiles.toml ({', '.join(old)}), which this "
        f"version no longer reads. To change it: {'; '.join(steps)}."
    )


def _profile(name: str, table: object) -> AgentProfile:
    from haybale_agents.chat.recipes import RECIPES  # the recipes build on this module

    where = f"[agents.{name}]"
    if not _NAME_RE.match(name):
        raise ProfileError(f"{where}: the name must be lower case letters, digits, '-' or '_'")
    if not isinstance(table, dict):
        raise ProfileError(f"{where} must be a table")
    old = old_format(name, table)
    if old is not None:
        raise ProfileError(old)
    unknown = sorted(set(table) - _KEYS)
    if unknown:
        raise ProfileError(f"{where}: unknown keys {', '.join(unknown)}")
    programs = ", ".join(RECIPES)
    program = table.get("program")
    command = table.get("command")
    if program is None and command is None:
        raise ProfileError(
            f"{where}: name a program Haywire has a recipe for (program = one of {programs}), "
            "or another program's command (command = [...])"
        )
    if program is not None and command is not None:
        raise ProfileError(
            f"{where}: 'program' and 'command' cannot both be given: Haywire knows a program's "
            "command; give 'path' when it is installed outside PATH"
        )
    if program is not None and (not isinstance(program, str) or program not in RECIPES):
        raise ProfileError(f"{where}: 'program' must be one of {programs}; another program takes 'command'")
    if command is not None and (
        not isinstance(command, list)
        or not command
        or not all(isinstance(part, str) and part for part in command)
    ):
        raise ProfileError(f"{where}: 'command' must be a non-empty list of strings")
    sandboxed = table.get("sandboxed", program is not None)
    if not isinstance(sandboxed, bool):
        raise ProfileError(f"{where}: 'sandboxed' must be true or false")
    if sandboxed and program is None:
        raise ProfileError(
            f"{where}: 'sandboxed = true' needs a program Haywire has a recipe for ({programs}); "
            "another program is always Open"
        )
    path = table.get("path")
    if path is not None:
        if program is None:
            raise ProfileError(
                f"{where}: 'path' is for a program Haywire has a recipe for; another program's "
                "executable is the first item of 'command'"
            )
        if not isinstance(path, str) or not os.path.isabs(path) or "\n" in path:
            raise ProfileError(f"{where}: 'path' must be the absolute path of the program's executable")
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
    volume = None if volume is None or volume == volume_key(name) else volume
    if volume is not None and sandboxed:
        raise ProfileError(
            f"{where}: 'volume' needs sandboxed = false: a sandboxed agent always starts in its own folder"
        )
    if sandboxed and program is not None:
        reserved = sorted(set(env) & set(RECIPES[program].env_names))
        if reserved:
            raise ProfileError(
                f"{where}: the sandboxed {RECIPES[program].label} sets {', '.join(reserved)} itself; "
                "the profile cannot pass it through"
            )
    local_only = table.get("local_only", True)
    if not isinstance(local_only, bool):
        raise ProfileError(f"{where}: 'local_only' must be true or false")
    model = table.get("model")
    if model is not None and (
        not isinstance(model, str) or not model.strip() or len(model) > MODEL_MAX or "\n" in model
    ):
        raise ProfileError(f"{where}: 'model' must be one line of at most {MODEL_MAX} characters")
    return AgentProfile(
        name=name,
        label=label.strip(),
        principal=principal.strip(),
        program=program,
        sandboxed=sandboxed,
        path=path,
        command=tuple(command) if command is not None else (),
        env=tuple(env),
        volume_key=volume,
        local_only=local_only,
        model=model.strip() if model is not None else None,
    )
