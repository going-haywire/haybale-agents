"""LLM endpoints: an OpenAI-compatible server, a model on it, and where its key comes from.

The second kind of profile in the profiles file (``chat.profiles``), beside the agents.
An admin makes them in the Agents editor; the file can also be written by hand::

    [endpoints.qwen-local]
    label = "Qwen 3 on Ollama"
    base_url = "http://localhost:11434/v1"
    model = "qwen3:8b"
    key_env = "OPENAI_API_KEY"   # left out: no key is sent (local servers)
    timeout_s = 120              # seconds without new text before the call fails

The file holds the *name* of the variable with the key, never the key: the studio reads
the variable from its own environment at each call. No agent is started with it (an
agent profile may not pass it through, ``chat.profiles``), and a key is never sent over
plain ``http`` to another machine.

Endpoint and agent names are one name space: a graph names an endpoint by its name, and
an agent profile answers a node by its name too (``llm.agent_backend``), so a name means one thing.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import tomlkit

from haybale_agents.chat import profiles
from haybale_agents.chat.profiles import ProfileError

DEFAULT_TIMEOUT_S = 120.0
MAX_TIMEOUT_S = 3600.0

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_KEYS = {"label", "base_url", "model", "key_env", "timeout_s"}


@dataclass(frozen=True)
class LlmEndpoint:
    """One OpenAI-compatible endpoint a node can call."""

    name: str
    """The profile's key in the file; a graph names the endpoint by it."""
    label: str
    base_url: str
    """The API's base, such as ``http://localhost:11434/v1``; ``/chat/completions`` is added to it."""
    model: str
    """The model name the server knows."""
    key_env: str | None = None
    """The environment variable holding the key; ``None`` sends no key."""
    timeout_s: float = DEFAULT_TIMEOUT_S
    """Seconds without an answer (or without new text, while streaming) before the call fails."""

    @property
    def local(self) -> bool:
        """Return whether the server is on this machine (a loopback host)."""
        return is_loopback(urlsplit(self.base_url).hostname or "")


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
    return [_endpoint(name, value) for name, value in table.items()]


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
            if entry.get(key) != value:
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
    table: dict[str, Any] = {
        "label": endpoint.label,
        "base_url": endpoint.base_url,
        "model": endpoint.model,
    }
    if endpoint.key_env:
        table["key_env"] = endpoint.key_env
    if endpoint.timeout_s != DEFAULT_TIMEOUT_S:
        timeout = endpoint.timeout_s
        table["timeout_s"] = int(timeout) if float(timeout).is_integer() else timeout
    return table


def _endpoint(name: str, table: object) -> LlmEndpoint:
    where = f"[endpoints.{name}]"
    if not _NAME_RE.match(name):
        raise ProfileError(f"{where}: the name must be lower case letters, digits, '-' or '_'")
    if not isinstance(table, dict):
        raise ProfileError(f"{where} must be a table")
    unknown = sorted(set(table) - _KEYS)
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
    timeout = table.get("timeout_s", DEFAULT_TIMEOUT_S)
    if isinstance(timeout, bool) or not isinstance(timeout, int | float) or not 0 < timeout <= MAX_TIMEOUT_S:
        raise ProfileError(
            f"{where}: 'timeout_s' must be seconds, more than 0 and at most {MAX_TIMEOUT_S:g}"
        )
    return LlmEndpoint(
        name=name,
        label=label.strip(),
        base_url=base_url,
        model=model.strip(),
        key_env=key_env or None,
        timeout_s=float(timeout),
    )
