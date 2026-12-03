"""Recipes: Haywire's lockdown of a harness's own tools, one per harness.

A recipe turns off a harness's own shell, file and web tools, so that the agent reaches
only the studio, through the Farmhand bridge. It applies when the profile names it
(``recipe = "opencode"``), declares its own tools locked or sandboxed, and starts in its
own folder. In a volume the starting folder decides: the agent's own tools are what
that folder sets up for its harness (``opencode.json``, ``.claude/settings.json`` …),
merged with the user's global settings. Haywire adds nothing there, and the agent counts
as at least ``edit`` (``AgentProfile.tools_open``).

A recipe changes no file of the user's and writes nothing into the agent's volume, where
the agent could edit it. It reaches the harness through the agent process's environment
and the ``_meta`` of ``session/new`` (repeated on ``session/resume`` and
``session/load``); goose's through a config folder in Haywire's own storage. Codex's also
names the session (``session/set_title``) once it is open: untitled, Codex names it in a
side thread that runs with the user's own Codex settings, shell included.

A recipe also keeps the MCP servers of the user's own settings away from the agent: only
the bridge stays. Claude Code gets ``strictMcpConfig``; Codex gets each server of the
user's ``config.toml`` switched off by name. OpenCode's permissions deny every tool but the
bridge's, and goose runs with a config of Haywire's that has none of the user's extensions.

Each recipe names the agent it locks, by the name the agent reports in ``initialize``:
started with any other, the chat stops the start, since the recipe would turn nothing off.
It names the versions it was checked with too, ``major.minor``: with any other version
the chat says the recipe is applied but not checked, as harnesses change their
configuration between releases.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from haybale_agents.chat.profiles import LOCKED, OPEN, SANDBOXED, AgentProfile
from haywire.api import library_storage_dir

BRIDGE_SERVER_NAME = "farmhand"
"""The name the chat gives the Farmhand bridge; recipes allow its tools by it."""

SESSION_TITLE = "Haywire conversation"
"""The title a recipe that names the session gives it; the chat ignores its echo."""

Prepare = Callable[[AgentProfile, Path], dict[str, str]]
"""Return the variables a recipe sets for ``profile``; may write into the folder it gets."""


@dataclass(frozen=True)
class Recipe:
    """How Haywire locks one harness's own tools."""

    id: str
    """The harness's id in *Find agents*, and the profile's ``recipe`` value."""
    label: str
    level: str
    """``locked`` (its own tools are gone) or ``sandboxed`` (what is left runs in its sandbox)."""
    turns_off: str
    """What it turns off, in words."""
    env_names: tuple[str, ...] = ()
    """The variables it sets; a profile may not pass them through from the studio."""
    prepare: Prepare | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    """Sent as ``_meta`` with ``session/new``, ``session/resume`` and ``session/load``."""
    agent: str = ""
    """The name the agent reports in ``initialize``; the chat starts no other with this recipe."""
    checked: tuple[str, ...] = ()
    """``major.minor`` versions of the agent it was checked with, live."""
    folder_settings: tuple[str, ...] = ()
    """Where in a starting folder the harness reads its settings, relative paths."""
    names_session: bool = False
    """Send ``session/set_title`` once a session is open, so the harness names none itself."""

    def environment(self, profile: AgentProfile) -> dict[str, str]:
        """Return the variables to set in the agent's environment."""
        if self.prepare is None:
            return {}
        return self.prepare(profile, recipe_folder(profile))

    def locks(self, name: str | None) -> bool:
        """Return whether the agent that answered ``initialize`` as ``name`` is the one this recipe locks."""
        return name == self.agent

    def checked_with(self, name: str | None, version: str | None) -> bool:
        """Return whether the agent that answered ``initialize`` is one this recipe was checked with."""
        if not self.checked or not version:
            return False
        if self.agent and name != self.agent:
            return False
        found = re.match(r"v?(\d+)\.(\d+)", version.strip())
        return found is not None and f"{found.group(1)}.{found.group(2)}" in self.checked

    @property
    def checked_text(self) -> str:
        """Return what it was checked with, in words."""
        if not self.checked:
            return "not checked live yet"
        return f"checked with {self.agent or self.label} {', '.join(self.checked)}"


def recipe_folder(profile: AgentProfile) -> Path:
    """Return the folder in Haywire's storage that holds ``profile``'s recipe files."""
    return library_storage_dir(__name__) / "recipes" / profile.name


# -- OpenCode --------------------------------------------------------------------

OPENCODE_PERMISSIONS = [
    {"action": "*", "resource": "*", "effect": "deny"},
    # Code Mode: JavaScript that calls only the tools listed here; its fetch falls under
    # webfetch, denied above. It keeps the bridge's tools out of the context until used.
    {"action": "execute", "resource": "*", "effect": "allow"},
    {"action": f"{BRIDGE_SERVER_NAME}_*", "resource": "*", "effect": "allow"},
]


def _opencode(profile: AgentProfile, folder: Path) -> dict[str, str]:
    return {"OPENCODE_CONFIG_CONTENT": json.dumps({"permissions": OPENCODE_PERMISSIONS})}


# -- Claude Code (claude-agent-acp) ---------------------------------------------

CLAUDE_TOOLS = (
    "Agent",
    "Task",
    "Bash",
    "BashOutput",
    "KillShell",
    "Monitor",
    "PowerShell",
    "Read",
    "Write",
    "Edit",
    "MultiEdit",
    "NotebookEdit",
    "NotebookRead",
    "Glob",
    "Grep",
    "LS",
    "WebFetch",
    "WebSearch",
)
"""Claude Code's built-in tools that reach the machine or the web. A bare name in
``disallowedTools`` removes the tool from the model's context; ``tools: []`` asks for
no built-in tool at all, and the list stays as a second lock."""


# -- Codex (codex-acp) -----------------------------------------------------------

CODEX_CONFIG = {
    "features": {"shell_tool": False},
    "web_search": "disabled",
    "sandbox_mode": "read-only",
    "approval_policy": "on-request",
}


def codex_servers(profile: AgentProfile) -> list[str]:
    """Return the MCP servers of the user's own Codex settings, by name.

    Codex reads ``config.toml`` in ``$CODEX_HOME``, ``~/.codex`` without it; the agent
    gets ``CODEX_HOME`` only when its profile passes it through.

    Raises:
        ValueError: If that file is there but cannot be read.
    """
    home = os.environ.get("CODEX_HOME") if "CODEX_HOME" in profile.env else None
    path = (Path(home) if home else Path.home() / ".codex") / "config.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{path} cannot be read: {exc}") from exc
    servers = data.get("mcp_servers")
    return sorted(servers) if isinstance(servers, dict) else []


def _codex(profile: AgentProfile, folder: Path) -> dict[str, str]:
    # An empty mcp_servers table does not clear the user's: each one is switched off by name.
    off = {name: {"enabled": False} for name in codex_servers(profile)}
    config = {**CODEX_CONFIG, "mcp_servers": off} if off else CODEX_CONFIG
    return {"CODEX_CONFIG": json.dumps(config), "INITIAL_AGENT_MODE": "read-only"}


# -- goose -----------------------------------------------------------------------

GOOSE_KEPT = ("GOOSE_PROVIDER", "GOOSE_MODEL", "OLLAMA_HOST", "OPENAI_HOST", "OPENAI_BASE_PATH")
"""Keys of the user's goose config the locked agent keeps: which model, never a secret."""

GOOSE_OFF = {
    "developer": "platform",  # its shell, files and images
    "analyze": "platform",  # reads code anywhere on the machine
    "extensionmanager": "platform",  # would switch the others back on
    "summon": "platform",  # subagents (delegate), and loading recipes
    "apps": "platform",
    "code_execution": "platform",
    "scheduler": "platform",
    "chatrecall": "platform",
    "summarize": "platform",
    "todo": "platform",
    "tom": "platform",
    "computercontroller": "builtin",
    "memory": "builtin",
    "autovisualiser": "builtin",
    "tutorial": "builtin",
}
"""goose's extensions, by name and type, all switched off: only the studio's tools stay,
and ``load_skill``, which reads the skills' own files."""

_YAML_SCALAR = re.compile(r"^[A-Za-z0-9_.:/@+-]+$")


def _yaml_value(line: str) -> str:
    """The plain scalar after the first ``:`` of ``line``, without quotes or a comment."""
    found = re.match(r"[^:]*:[ \t]*[\"']?([^\"'\n#]*?)[\"']?[ \t]*(?:#.*)?$", line)
    return found.group(1).strip() if found else ""


def _goose_model(user_config: str) -> dict[str, str]:
    """``GOOSE_PROVIDER`` and ``GOOSE_MODEL`` from goose's newer layout (1.5x and later).

    ``goose configure`` writes ``active_provider: ollama`` and the model under
    ``providers: ollama: model:``, no longer the two top-level keys. Read as text: only those
    two values, nothing nested deeper.
    """
    lines = user_config.splitlines()
    provider = next((_yaml_value(line) for line in lines if line.startswith("active_provider:")), "")
    if not provider:
        return {}
    model, inside, current = "", False, ""
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            inside = line.split(":", 1)[0] == "providers"
            continue
        if not inside:
            continue
        if indent <= 2:
            current = line.strip().split(":", 1)[0].strip("\"'")
        elif current == provider and line.strip().startswith("model:"):
            model = _yaml_value(line.strip())
            break
    return {"GOOSE_PROVIDER": provider, "GOOSE_MODEL": model}


def goose_config(user_config: str | None, profile: AgentProfile) -> str:
    """Return the ``config.yaml`` a locked goose runs with: the user's model, no extensions."""
    lines = [f"# Written by haybale-agents for the agent {profile.name}: goose with its own tools locked."]
    newer = _goose_model(user_config or "")
    for key in GOOSE_KEPT:
        found = re.search(rf"(?m)^{key}:.*$", user_config or "")
        value = _yaml_value(found.group(0)) if found else newer.get(key, "")
        if value and _YAML_SCALAR.match(value):
            lines.append(f"{key}: {json.dumps(value)}")
    lines.append("extensions:")
    for name, kind in GOOSE_OFF.items():
        lines += [
            f"  {name}:",
            "    enabled: false",
            f"    type: {kind}",
            f"    name: {name}",
            '    description: ""',
            "    bundled: true",
            "    timeout: 300",
        ]
    return "\n".join(lines) + "\n"


def goose_user_config() -> Path:
    """Return where goose keeps the user's ``config.yaml``, as goose finds it."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "Block" / "goose" / "config" / "config.yaml"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / "goose" / "config.yaml"


def _goose(profile: AgentProfile, folder: Path) -> dict[str, str]:
    user = goose_user_config()
    try:
        text: str | None = user.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = None
    config = folder / "config" / "config.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(goose_config(text, profile), encoding="utf-8")
    return {"GOOSE_PATH_ROOT": str(folder)}


RECIPES: dict[str, Recipe] = {
    recipe.id: recipe
    for recipe in (
        Recipe(
            "opencode",
            "OpenCode",
            LOCKED,
            "every built-in tool (shell, files, web, subagents); only the studio's tools stay",
            env_names=("OPENCODE_CONFIG_CONTENT",),
            prepare=_opencode,
            agent="OpenCode",
            checked=("2.4",),
            folder_settings=("opencode.json", "opencode.jsonc", ".opencode"),
        ),
        Recipe(
            "claude",
            "Claude Code",
            LOCKED,
            "every built-in tool (shell, files, web, subagents); only the studio's tools stay",
            meta={
                "claudeCode": {
                    # strictMcpConfig: only the session's MCP servers (the bridge), none of
                    # the user's own (~/.claude.json, plugins).
                    "options": {"tools": [], "disallowedTools": list(CLAUDE_TOOLS), "strictMcpConfig": True}
                }
            },
            agent="@agentclientprotocol/claude-agent-acp",
            checked=("0.113",),
            folder_settings=(".claude/settings.json", ".claude/settings.local.json"),
        ),
        Recipe(
            "codex",
            "Codex",
            SANDBOXED,
            "its shell and web search; file edits run in a read-only sandbox and ask first",
            env_names=("CODEX_CONFIG", "INITIAL_AGENT_MODE"),
            prepare=_codex,
            agent="@agentclientprotocol/codex-acp",
            checked=("2.12",),
            folder_settings=(".codex",),
            names_session=True,
        ),
        Recipe(
            "goose",
            "goose",
            LOCKED,
            "every extension of its own (shell, files, subagents, the extension manager); it keeps your model",
            env_names=("GOOSE_PATH_ROOT",),
            prepare=_goose,
            agent="goose",
            checked=("1.61",),
        ),
    )
}
"""The recipes, by harness id."""


def recipe_for(profile: AgentProfile) -> Recipe | None:
    """Return the recipe that applies to ``profile``: named, its tools not open, in its own folder."""
    if profile.recipe is None or profile.own_tools == OPEN or not profile.uses_own_folder:
        return None
    return RECIPES.get(profile.recipe)


def folder_settings_in(recipe_id: str | None, location: Path) -> list[str]:
    """Return the settings for recipe ``recipe_id``'s harness that folder ``location`` holds, as relative paths."""
    recipe = RECIPES.get(recipe_id or "")
    if recipe is None:
        return []
    found = []
    for rel in recipe.folder_settings:
        try:
            if (location / rel).exists():
                found.append(rel)
        except OSError:  # a folder the studio may not enter: nothing found there
            continue
    return found


def own_tools_text(profile: AgentProfile) -> str:
    """Return, in words, what the agent's own tools are."""
    if not profile.uses_own_folder:
        return "own tools as its starting folder sets them up"
    if profile.own_tools == OPEN:
        return "own tools open"
    recipe = recipe_for(profile)
    if recipe is not None:
        return f"own tools {recipe.level} by Haywire's {recipe.label} recipe"
    return f"own tools {profile.own_tools}: your declaration, not enforced"


def tools_text(profile: AgentProfile) -> str:
    """Return the Agents editor row's short words for the agent's own tools."""
    if not profile.uses_own_folder:
        return "tools from folder"
    if profile.own_tools == OPEN:
        return "tools open"
    recipe = recipe_for(profile)
    if recipe is None:
        return f"tools {profile.own_tools}, not enforced"
    return f"tools {recipe.level}"


def start_notice(profile: AgentProfile, name: str | None, version: str | None) -> tuple[str, str]:
    """Return the chat's notice on what the started agent's own tools are, and its tone."""
    if not profile.uses_own_folder:
        return (
            f"It starts in {profile.volume_key}: its own tools are what that folder sets up for its "
            "harness, merged with your global settings. Haywire adds no lock.",
            "info",
        )
    if profile.own_tools == OPEN:
        return ("Its own tools (shell, files, web) are open.", "info")
    recipe = recipe_for(profile)
    if recipe is None:
        return (
            f"Its own tools are declared {profile.own_tools}, but Haywire has no recipe for this "
            "harness: nothing enforces it.",
            "warning",
        )
    if recipe.checked_with(name, version):
        return (
            f"Haywire's {recipe.label} recipe turned off {recipe.turns_off} ({recipe.checked_text}).",
            "info",
        )
    agent = " ".join(part for part in (name, version) if part) or "this agent"
    return (
        f"Haywire's {recipe.label} recipe is applied to turn off {recipe.turns_off}, but it is "
        f"not checked with {agent} ({recipe.checked_text}): check what the agent can do.",
        "warning",
    )
