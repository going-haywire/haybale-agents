"""LLM endpoints: what answers the LLM nodes. Two kinds, one table.

The second kind of profile in the profiles file (``chat.profiles``), beside the chat
agents. An admin makes them under *LLM endpoints* in the Agents editor; the file can also
be written by hand.

**A server**: an OpenAI-compatible server, a model on it, and where its key comes from::

    [endpoints.qwen-local]
    label = "Qwen 3 on Ollama"
    base_url = "http://localhost:11434/v1"
    model = "qwen3:8b"
    key_env = "OPENAI_API_KEY"   # left out: no key is sent (local servers)
    timeout_s = 120              # seconds without new text before the call fails

**An agent program**: a program Haywire has a recipe for, so a subscription (Claude Code,
Codex, …) answers the nodes. It runs sandboxed, with no MCP servers and none of the user's
own settings for it, a fresh session per call (``llm.agent_backend``, ``llm.agent_program``)::

    [endpoints.claude-sonnet]
    label = "Claude Code (Sonnet)"
    program = "claude"           # one of the recipes (chat.recipes)
    model = "sonnet"             # the agent's value for it; left out: its default
    path = "/opt/bin/claude-agent-acp"  # only when it is installed outside PATH
    env = ["ANTHROPIC_API_KEY"]  # names of variables passed through from the studio
    timeout_s = 120              # seconds without any word from the agent before the call fails

**What it supports**: either kind may carry a feature table (``llm.capabilities``). Each
feature is ``true`` (supported) or ``false`` (not supported); one left out is unknown, and
an endpoint without the table has every feature unknown. ``owner`` names the values the
owner set, which the editor's detection leaves alone::

    [endpoints.qwen-local.features]
    temperature = true
    image_input = false
    owner = ["image_input"]

The features are ``temperature``, ``top_p``, ``max_tokens``, ``seed``, ``stop``, ``reasoning_effort``,
``structured_output``, ``image_input`` and ``embeddings``. A name this version does not know
is kept and ignored, so a file written by a newer version still loads.

The file holds the *name* of a variable with a key, never the key: the studio reads the
variable from its own environment at each call. No agent, chat or endpoint, is started
with a server's key (it may not pass it through), and a key is never sent over plain
``http`` to another machine.

Endpoint and chat agent names are one name space, so a name means one thing.
"""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import tomlkit

from haybale_agents.chat import profiles
from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm.capabilities import AGENT_FIXED

DEFAULT_TIMEOUT_S = 120.0
MAX_TIMEOUT_S = 3600.0

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SERVER_KEYS = {"label", "base_url", "model", "key_env", "timeout_s", "features"}
_AGENT_KEYS = {"label", "program", "model", "path", "env", "timeout_s", "features"}


@dataclass(frozen=True)
class LlmEndpoint:
    """One endpoint a node can call: a server (``base_url``) or an agent program (``program``)."""

    name: str
    """The profile's key in the file; a graph names the endpoint by it."""
    label: str
    base_url: str = ""
    """A server's API base, such as ``http://localhost:11434/v1``; ``/chat/completions`` is
    added to it. Empty for an agent program."""
    model: str = ""
    """The model: the name the server knows, or the agent's value for it (empty: its default)."""
    key_env: str | None = None
    """A server's variable holding the key; ``None`` sends no key."""
    timeout_s: float = DEFAULT_TIMEOUT_S
    """Seconds without an answer (or without new text, while streaming) before the call fails;
    for an agent, without any word from it once the prompt is sent."""
    program: str | None = None
    """An agent program's recipe id (``chat.recipes``); ``None`` for a server."""
    path: str | None = None
    """An agent program's executable, when it is installed outside ``PATH``."""
    env: tuple[str, ...] = ()
    """An agent program's variables, passed from the studio's environment by name."""
    features: tuple[tuple[str, bool], ...] = ()
    """The feature table (``llm.capabilities``): a value per feature known, in the file's order.
    A feature left out is unknown."""
    owner: tuple[str, ...] = ()
    """The features whose value the owner set; detection leaves them alone."""

    def supports(self, key: str) -> bool | None:
        """Return whether the endpoint supports feature ``key``; ``None``: unknown.

        An agent program never supports what the agent protocol cannot carry, whatever its table says.
        """
        if self.is_agent and key in AGENT_FIXED:
            return False
        return dict(self.features).get(key)

    @property
    def is_agent(self) -> bool:
        """Return whether an agent program answers, not a server."""
        return self.program is not None

    @property
    def local(self) -> bool:
        """Return whether it answers from this machine: an agent program, or a loopback server."""
        return self.is_agent or is_loopback(urlsplit(self.base_url).hostname or "")

    def agent_profile(self) -> profiles.AgentProfile:
        """Return the sandboxed agent profile an agent program starts as (``llm.agent_backend``).

        It has no principal: the agent gets no MCP server, so no bridge connects as anyone.
        """
        return profiles.AgentProfile(
            name=self.name,
            label=self.label,
            principal="",
            program=self.program,
            sandboxed=True,
            path=self.path,
            env=self.env,
            model=self.model or None,
        )


def is_loopback(host: str) -> bool:
    """Return whether ``host`` names this machine."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load_endpoints(path: Path | None = None) -> list[LlmEndpoint]:
    """Return the endpoints in the profiles file, in file order.

    Raises:
        ProfileError: If the file is wrong, agents included (one file, one error).
    """
    path = path if path is not None else profiles.profiles_path()
    data = profiles.load_data(path)
    profiles.agents_from(data, path)
    return endpoints_from(data, path)


def endpoints_from(data: dict[str, Any], where: object) -> list[LlmEndpoint]:
    """Return the endpoints of the parsed file ``data``.

    Raises:
        ProfileError: If an endpoint is incomplete or wrong.
    """
    table = data.get("endpoints", {})
    if not isinstance(table, dict):
        raise ProfileError(f"{where}: 'endpoints' must be a table of [endpoints.<name>] tables")
    found = [_endpoint(name, value) for name, value in table.items()]
    keys = {e.key_env: e.name for e in found if e.key_env}
    for endpoint in found:
        for variable in endpoint.env:
            if variable in keys:
                raise ProfileError(
                    f"{where}: [endpoints.{endpoint.name}] passes {variable} through, the key of the "
                    f"LLM endpoint {keys[variable]!r}; an agent never gets a server's key"
                )
    return found


def check_endpoint(endpoint: LlmEndpoint) -> None:
    """Check ``endpoint`` as the file's reader would.

    Raises:
        ProfileError: If a field is wrong.
    """
    _endpoint(endpoint.name, _table(endpoint))


def save_endpoint(endpoint: LlmEndpoint, path: Path | None = None, *, new: bool = False) -> None:
    """Write ``endpoint`` into the file, replacing the endpoint of the same name.

    Everything else in the file stays as it was, comments included.

    Raises:
        ProfileError: If the endpoint is wrong, the file has an error, ``new`` and the
            name is taken (by an endpoint or an agent), or an agent passes its key through.
    """
    check_endpoint(endpoint)
    path = path if path is not None else profiles.profiles_path()
    with profiles.WRITE_LOCK:
        doc = profiles.read_doc(path)
        table = doc.get("endpoints")
        if table is None:
            table = tomlkit.table(is_super_table=True)
            doc["endpoints"] = table
        if new and endpoint.name in table:
            raise ProfileError(f"An LLM endpoint named {endpoint.name!r} exists already.")
        entry = table.get(endpoint.name)
        if entry is None:
            entry = tomlkit.table()
            table[endpoint.name] = entry
        values = _table(endpoint)
        for key in list(entry):
            if key not in values:
                del entry[key]
        for key, value in values.items():
            if key == "features":
                entry[key] = _features_table(value)
            elif entry.get(key) != value:
                entry[key] = value
        profiles.replace_checked(path, doc)


def delete_endpoint(name: str, path: Path | None = None) -> bool:
    """Remove endpoint ``name`` from the file; return whether it was there.

    Raises:
        ProfileError: If the file has an error.
    """
    path = path if path is not None else profiles.profiles_path()
    with profiles.WRITE_LOCK:
        doc = profiles.read_doc(path)
        table = doc.get("endpoints")
        if table is None or name not in table:
            return False
        del table[name]
        profiles.replace_checked(path, doc)
        return True


def _table(endpoint: LlmEndpoint) -> dict[str, Any]:
    """Return the file's table for ``endpoint``; defaults are left out."""
    table: dict[str, Any] = {"label": endpoint.label}
    if endpoint.is_agent:
        table["program"] = endpoint.program
        if endpoint.model:
            table["model"] = endpoint.model
        if endpoint.path is not None:
            table["path"] = endpoint.path
        if endpoint.env:
            table["env"] = list(endpoint.env)
    else:
        table["base_url"] = endpoint.base_url
        table["model"] = endpoint.model
        if endpoint.key_env:
            table["key_env"] = endpoint.key_env
    if endpoint.timeout_s != DEFAULT_TIMEOUT_S:
        timeout = endpoint.timeout_s
        table["timeout_s"] = int(timeout) if float(timeout).is_integer() else timeout
    if endpoint.features or endpoint.owner:
        features: dict[str, Any] = dict(endpoint.features)
        if endpoint.owner:
            features["owner"] = list(endpoint.owner)
        table["features"] = features
    return table


def _features_table(values: dict[str, Any]) -> Any:
    """Return the feature table as a TOML sub-table: ``[endpoints.<name>.features]``."""
    table = tomlkit.table()
    for key, value in values.items():
        table[key] = value
    return table


def _features(table: dict[str, Any], where: str) -> tuple[tuple[tuple[str, bool], ...], tuple[str, ...]]:
    """Return the feature table's values and the owner's names, checked."""
    raw = table.get("features", {})
    if not isinstance(raw, dict):
        raise ProfileError(f"{where}: 'features' must be a table of feature = true or false")
    values: list[tuple[str, bool]] = []
    for key, value in raw.items():
        if key == "owner":
            continue
        if not isinstance(value, bool):
            raise ProfileError(f"{where}: features.{key} must be true or false (leave it out for unknown)")
        values.append((str(key), value))
    owner = raw.get("owner", [])
    if not isinstance(owner, list) or not all(isinstance(item, str) for item in owner):
        raise ProfileError(f"{where}: features.owner must be a list of feature names")
    return tuple(values), tuple(dict.fromkeys(owner))


def _endpoint(name: str, table: object) -> LlmEndpoint:
    where = f"[endpoints.{name}]"
    if not _NAME_RE.match(name):
        raise ProfileError(f"{where}: the name must be lower case letters, digits, '-' or '_'")
    if not isinstance(table, dict):
        raise ProfileError(f"{where} must be a table")
    if "program" in table:
        return _agent_endpoint(name, table, where)
    unknown = sorted(set(table) - _SERVER_KEYS)
    if unknown:
        raise ProfileError(f"{where}: unknown keys {', '.join(unknown)}")
    base_url = table.get("base_url")
    if not isinstance(base_url, str) or not base_url.strip():
        raise ProfileError(
            f"{where}: 'base_url' must be the API's address, such as http://localhost:11434/v1"
        )
    base_url = base_url.strip().rstrip("/")
    parts = urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ProfileError(f"{where}: 'base_url' must start with http:// or https:// and name a host")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise ProfileError(f"{where}: 'base_url' takes no query, fragment or credentials")
    model = table.get("model")
    if not isinstance(model, str) or not model.strip() or "\n" in model:
        raise ProfileError(f"{where}: 'model' must name the model, on one line")
    label = table.get("label", name)
    if not isinstance(label, str) or not label.strip():
        raise ProfileError(f"{where}: 'label' must be a non-empty string")
    key_env = table.get("key_env")
    if key_env is not None and (not isinstance(key_env, str) or not _ENV_RE.match(key_env)):
        raise ProfileError(f"{where}: 'key_env' must be the name of an environment variable")
    if key_env and parts.scheme == "http" and not is_loopback(parts.hostname):
        raise ProfileError(
            f"{where}: the key would cross the network unencrypted: use https://, "
            "or leave 'key_env' out for a server that needs no key"
        )
    timeout = _timeout(table, where)
    features, owner = _features(table, where)
    return LlmEndpoint(
        name=name,
        label=label.strip(),
        base_url=base_url,
        model=model.strip(),
        key_env=key_env or None,
        timeout_s=float(timeout),
        features=features,
        owner=owner,
    )


def _timeout(table: dict[str, Any], where: str) -> float:
    timeout = table.get("timeout_s", DEFAULT_TIMEOUT_S)
    if isinstance(timeout, bool) or not isinstance(timeout, int | float) or not 0 < timeout <= MAX_TIMEOUT_S:
        raise ProfileError(
            f"{where}: 'timeout_s' must be seconds, more than 0 and at most {MAX_TIMEOUT_S:g}"
        )
    return float(timeout)


def _agent_endpoint(name: str, table: dict[str, Any], where: str) -> LlmEndpoint:
    from haybale_agents.chat.recipes import RECIPES  # the recipes build on chat.profiles

    unknown = sorted(set(table) - _AGENT_KEYS)
    if unknown:
        raise ProfileError(
            f"{where}: unknown keys {', '.join(unknown)} (an agent program takes "
            f"{', '.join(sorted(_AGENT_KEYS))})"
        )
    programs = ", ".join(RECIPES)
    program = table.get("program")
    if not isinstance(program, str) or program not in RECIPES:
        raise ProfileError(f"{where}: 'program' must be one of {programs}")
    recipe = RECIPES[program]
    label = table.get("label", name)
    if not isinstance(label, str) or not label.strip():
        raise ProfileError(f"{where}: 'label' must be a non-empty string")
    model = table.get("model", "")
    if not isinstance(model, str) or len(model) > profiles.MODEL_MAX or "\n" in model:
        raise ProfileError(f"{where}: 'model' must be one line of at most {profiles.MODEL_MAX} characters")
    path = table.get("path")
    if path is not None and (not isinstance(path, str) or not os.path.isabs(path) or "\n" in path):
        raise ProfileError(f"{where}: 'path' must be the absolute path of the program's executable")
    env = table.get("env", [])
    if not isinstance(env, list) or not all(isinstance(item, str) and _ENV_RE.match(item) for item in env):
        raise ProfileError(f"{where}: 'env' must be a list of environment variable names")
    reserved = sorted(set(env) & set(recipe.env_names) | set(env) & set(recipe.node_env))
    if reserved:
        raise ProfileError(
            f"{where}: Haywire's {recipe.label} recipe sets {', '.join(reserved)} itself; "
            "the endpoint cannot pass it through"
        )
    features, owner = _features(table, where)
    return LlmEndpoint(
        name=name,
        label=label.strip(),
        model=model.strip(),
        timeout_s=_timeout(table, where),
        program=program,
        path=path,
        env=tuple(env),
        features=features,
        owner=owner,
    )
