"""Find the ACP agent harnesses on this machine: the Agents editor's *Find agents*.

For each harness it knows, it looks for the executable and asks the harness its version
and, where the harness has one, its own sign-in status command. It runs nothing else,
and installs nothing:

- **npx and uvx are never run.** A harness counts only when its executable is installed.
- **A mise shim runs only through the real binary** that ``mise which`` names (which
  installs nothing). A shim whose tool is not active is not run: mise's lazy tools
  install themselves on their first run. An executable that resolves to aqua or pkgx,
  or a script that starts through npx, uvx or pkgx, is not run either.
- **Every command runs with mise offline and its auto-install off**, in an empty
  temporary folder (never the project, whose own config could change what runs), with
  the environment the agent would get: the trimmed set, and the harness's key variables
  the studio has.
- **Each command has a timeout**; on it, or when the search is cancelled, the command's
  whole process group is killed. Output beyond 64 KB is dropped.

It reads no credential file and keeps nothing of a status command's answer but whether
the harness is signed in and how (never an account name or e-mail). Where the model runs
comes from that answer and from one named key of the harness's own config: OpenCode's
``model``, goose's ``GOOSE_PROVIDER``, Codex's ``model_provider``. It sends nothing over
the network itself; a harness's own status command may (a token refresh, say).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import tempfile
import tomllib
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from acp.transports import default_environment

from haybale_agents.chat.profiles import LOCAL_MODEL, MODEL_BY_MAX, OPEN, PROVIDER_MODEL, AgentProfile
from haybale_agents.chat.recipes import RECIPES
from haybale_agents.chat.session import _SIGKILL, _signal_group, _spawn_kwargs

logger = logging.getLogger(__name__)

COMMAND_TIMEOUT_S = 15.0
"""How long one version or status command may take. A cold Node CLI can take 7 s."""

CONCURRENCY = 4
"""How many harnesses are asked at once."""

OUTPUT_LIMIT = 64 * 1024
"""Bytes kept of each stream of a command's output."""

GUARD_ENV = {
    "MISE_OFFLINE": "1",
    "MISE_AUTO_INSTALL": "0",
    "MISE_EXEC_AUTO_INSTALL": "0",
    "MISE_NOT_FOUND_AUTO_INSTALL": "0",
}
"""Set for every command. ``MISE_OFFLINE`` is the one that stops a lazy shim's install
(checked with mise 2026.11.12); the others are kept in case a later mise honours them."""

INSTALLING_LAUNCHERS = {"aqua": "aqua", "aqua-proxy": "aqua", "pkgx": "pkgx"}
"""Executables that install a tool on its first run, by their real file name."""

FETCHING_SHEBANG = re.compile(rb"^#!.*\b(npx|uvx|pkgx|bunx|pnpx)\b")
"""A script that starts through one of these may download a package."""

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
LOCAL_SERVERS = {11434: "Ollama", 1234: "LM Studio", 8080: "llama-server"}
LOCAL_PROVIDERS = {
    "ollama": "Ollama",
    "lmstudio": "LM Studio",
    "llama.cpp": "llama-server",
    "llamacpp": "llama-server",
}
"""Provider ids that mean a server on this machine, as harness configs name them."""

PROVIDER_NAMES = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "google": "Google",
    "gemini": "Google",
    "opencode": "OpenCode Zen",
    "openrouter": "OpenRouter",
    "github-copilot": "GitHub",
    "groq": "Groq",
    "mistral": "Mistral",
    "deepseek": "DeepSeek",
    "xai": "xAI",
    "databricks": "Databricks",
    "azure": "Azure OpenAI",
    "bedrock": "Amazon Bedrock",
    "aws_bedrock": "Amazon Bedrock",
    "vertex": "Google Vertex AI",
    "gcp_vertex_ai": "Google Vertex AI",
}

# -- what a search finds ------------------------------------------------------

FOUND = "found"
MISSING = "missing"
NOT_RUN = "not run"
SLOW = "slow"
FAILED = "failed"
"""States of a finding: found and asked; not on ``PATH``; on it but not run (it may
install itself); no answer within the timeout; the check itself failed."""


@dataclass(frozen=True)
class SignIn:
    """Whether a harness is signed in, by its own status command; never who."""

    signed_in: bool | None
    """``None``: the answer could not be read."""
    how: str = ""
    """The kind of sign-in (``claude.ai subscription``, ``API key``), never an account."""
    provider: str = ""
    """The provider the sign-in points at, where the status says (Claude's ``apiProvider``)."""


@dataclass(frozen=True)
class ModelPlace:
    """Where a harness's model runs, as far as the search can tell."""

    runs: str | None
    """``local``, ``provider``, or ``None``: not determined."""
    by: str
    """Who runs it, or why it is not determined, in words."""


@dataclass(frozen=True)
class Ran:
    """A command's result; ``returncode`` is ``None`` when it timed out."""

    returncode: int | None
    out: str = ""
    err: str = ""


@dataclass(frozen=True)
class Resolved:
    """Where an executable is, and whether the search may run it."""

    path: str | None
    """The real file to run; ``None`` when it is missing or must not be run."""
    found: bool
    """Whether ``PATH`` has it at all."""
    reason: str = ""
    """Why it is not run."""
    via: tuple[str, ...] = ()
    """Commands run to find it (``mise which <name>``)."""


ModelReader = Callable[[Path, "SignIn | None", tuple[str, ...]], ModelPlace]
StatusReader = Callable[[Ran], SignIn]


@dataclass(frozen=True)
class Harness:
    """A harness the search knows: its executable, its own commands, and its ACP command."""

    id: str
    """Also the name a profile made from it gets."""
    label: str
    executable: str
    """The harness's CLI, asked for its version and sign-in."""
    acp: tuple[str, ...]
    """The command a profile runs; its first item is the executable or the ACP adapter."""
    model: ModelReader
    version: tuple[str, ...] | None = ("--version",)
    """Arguments of its version command; ``None``: none is documented, so only its presence counts."""
    status: tuple[str, ...] | None = None
    """Arguments of its sign-in status command; ``None``: it has none."""
    read_status: StatusReader | None = None
    adapter_package: str = ""
    """The npm package of the ACP adapter, when ``acp`` runs one instead of the CLI."""
    keys: tuple[str, ...] = ()
    """Environment variables that sign it in; passed to the agent when the studio has them."""
    note: str = ""

    @property
    def adapter(self) -> str | None:
        """Return the adapter's executable, or ``None`` when the CLI speaks ACP itself."""
        return self.acp[0] if self.acp[0] != self.executable else None

    def commands(self) -> list[str]:
        """Return the commands the search may run for this harness, as shown to the admin."""
        shown = []
        if self.version is not None:
            shown.append(" ".join((self.executable, *self.version)))
        if self.status is not None:
            shown.append(" ".join((self.executable, *self.status)))
        return shown


@dataclass
class Finding:
    """What the search found for one harness."""

    harness: Harness
    state: str
    reason: str = ""
    version: str = ""
    sign_in: SignIn | None = None
    adapter_found: bool | None = None
    """For a harness with an adapter: whether the adapter is installed and may run."""
    adapter_reason: str = ""
    model: ModelPlace | None = None
    keys_set: tuple[str, ...] = ()
    ran: list[str] = field(default_factory=list)
    """The commands that ran, as shown."""

    @property
    def ready(self) -> bool:
        """Return whether a profile made from this finding can start."""
        if self.state != FOUND:
            return False
        return self.harness.adapter is None or bool(self.adapter_found)

    @property
    def why_not_ready(self) -> str:
        """Return why :attr:`ready` is false, in words; empty when it is true."""
        if self.ready:
            return ""
        if self.state != FOUND:
            return self.reason
        return self.adapter_reason

    def profile(self, taken: Collection[str] = ()) -> AgentProfile:
        """Return the profile this finding suggests, under a name not in ``taken``.

        A harness Haywire has a recipe for is proposed with its own tools locked by it.
        """
        name = _free_name(self.harness.id, taken)
        model = self.model or ModelPlace(None, "")
        recipe = RECIPES.get(self.harness.id)
        return AgentProfile(
            name=name,
            label=self.harness.label,
            command=self.harness.acp,
            principal=f"chat-{name}",
            env=self.keys_set,
            own_tools=recipe.level if recipe is not None else OPEN,
            model_runs=model.runs,
            model_by=model.by[:MODEL_BY_MAX] if model.runs is not None else "",
            recipe=recipe.id if recipe is not None else None,
        )


def _free_name(base: str, taken: Collection[str]) -> str:
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


# -- reading status answers ----------------------------------------------------


def _read_claude(ran: Ran) -> SignIn:
    """``claude auth status`` prints JSON; only ``loggedIn``, ``authMethod`` and ``apiProvider`` are kept."""
    try:
        data = json.loads(ran.out)
    except ValueError:
        return SignIn(None, "its answer could not be read")
    if not isinstance(data, dict) or not isinstance(data.get("loggedIn"), bool):
        return SignIn(None, "its answer could not be read")
    method = data.get("authMethod")
    how = {"claude.ai": "claude.ai subscription", "console": "Anthropic Console", "api_key": "API key"}.get(
        method if isinstance(method, str) else "", _plain(method)
    )
    provider = data.get("apiProvider")
    return SignIn(data["loggedIn"], how if data["loggedIn"] else "", _plain(provider))


def _read_codex(ran: Ran) -> SignIn:
    """``codex login status`` exits 0 when signed in and 1 when not."""
    text = f"{ran.out}\n{ran.err}"
    if ran.returncode == 0:
        if "ChatGPT" in text:
            return SignIn(True, "ChatGPT account")
        if re.search(r"api key", text, re.IGNORECASE):
            return SignIn(True, "API key")
        return SignIn(True)
    if re.search(r"not logged in", text, re.IGNORECASE):
        return SignIn(False)
    return SignIn(None, f"it exited with {ran.returncode}")


def _read_opencode(ran: Ran) -> SignIn:
    """``opencode auth list``: no logins still runs OpenCode's own hosted models."""
    if ran.returncode != 0:
        return SignIn(None, f"it exited with {ran.returncode}")
    if re.search(r"no (authenticated|credentials)", ran.out, re.IGNORECASE):
        return SignIn(False, "no provider login")
    return SignIn(True, "provider login")


def _read_cursor(ran: Ran) -> SignIn:
    """``cursor-agent status --format json``; read for a yes or no only."""
    with contextlib.suppress(ValueError):
        data = json.loads(ran.out)
        if isinstance(data, dict):
            for key in ("isAuthenticated", "authenticated", "loggedIn", "logged_in", "isLoggedIn"):
                if isinstance(data.get(key), bool):
                    return SignIn(data[key])
    text = f"{ran.out}\n{ran.err}"
    if re.search(r"not (logged in|authenticated)", text, re.IGNORECASE):
        return SignIn(False)
    if re.search(r"(logged in|authenticated)", text, re.IGNORECASE):
        return SignIn(True)
    return SignIn(None, "its answer could not be read")


def _plain(value: object) -> str:
    """Return ``value`` when it is a short plain word, otherwise nothing (never free text)."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9 ._-]{1,40}", value):
        return value
    return ""


# -- where the model runs ------------------------------------------------------


def local_server(url: str) -> str | None:
    """Return ``url``'s server as ``Ollama (localhost:11434)`` when it is on this machine."""
    text = url if "//" in url else f"http://{url}"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host not in LOCAL_HOSTS:
        return None
    where = f"{host}:{port}" if port else host
    name = LOCAL_SERVERS.get(port or 0)
    return f"{name} ({where})" if name else f"a server on this machine ({where})"


def _provider(pid: str) -> ModelPlace:
    if pid.lower() in LOCAL_PROVIDERS:
        return ModelPlace(LOCAL_MODEL, LOCAL_PROVIDERS[pid.lower()])
    return ModelPlace(PROVIDER_MODEL, PROVIDER_NAMES.get(pid.lower(), _plain(pid) or "its provider"))


def _read_file(path: Path) -> str | None:
    try:
        with path.open("rb") as f:
            return f.read(OUTPUT_LIMIT).decode("utf-8", errors="replace")
    except OSError:
        return None


def _model_opencode(home: Path, sign_in: SignIn | None, keys: tuple[str, ...]) -> ModelPlace:
    """OpenCode's ``model`` (``provider/model``) and that provider's ``baseURL``; else its logins."""
    text = _read_file(home / ".config" / "opencode" / "opencode.json")
    config: Any = None
    if text is not None:
        try:
            config = json.loads(text)
        except ValueError:
            return ModelPlace(None, "its opencode.json could not be read")
    model = config.get("model") if isinstance(config, dict) else None
    if isinstance(model, str) and "/" in model:
        pid = model.split("/", 1)[0]
        providers = config.get("provider")
        entry = providers.get(pid) if isinstance(providers, dict) else None
        options = entry.get("options") if isinstance(entry, dict) else None
        base = options.get("baseURL") if isinstance(options, dict) else None
        if isinstance(base, str):
            local = local_server(base)
            if local is not None:
                return ModelPlace(LOCAL_MODEL, local)
        return _provider(pid)
    if (sign_in is not None and sign_in.signed_in) or keys:
        return ModelPlace(None, "OpenCode picks it from its logins and keys")
    return ModelPlace(PROVIDER_MODEL, "OpenCode Zen (OpenCode's hosted models)")


def _model_goose(home: Path, sign_in: SignIn | None, keys: tuple[str, ...]) -> ModelPlace:
    """goose's ``GOOSE_PROVIDER`` (and ``OLLAMA_HOST``) in its ``config.yaml``."""
    text = _read_file(home / ".config" / "goose" / "config.yaml") or ""
    found = re.search(r"(?m)^GOOSE_PROVIDER:\s*[\"']?([A-Za-z0-9_.-]+)", text)
    if found is None:
        return ModelPlace(None, "no provider set up yet (goose configure)")
    pid = found.group(1)
    if pid.lower() == "ollama":
        host = re.search(r"(?m)^OLLAMA_HOST:\s*[\"']?([^\"'\s]+)", text)
        if host is not None and local_server(host.group(1)) is None:
            return ModelPlace(PROVIDER_MODEL, "Ollama on another machine")
        return ModelPlace(LOCAL_MODEL, local_server(host.group(1)) if host else "Ollama (localhost:11434)")
    return _provider(pid)


def _model_codex(home: Path, sign_in: SignIn | None, keys: tuple[str, ...]) -> ModelPlace:
    """Codex's ``model_provider`` (its profile's first), and that provider's ``base_url``."""
    text = _read_file(home / ".codex" / "config.toml")
    config: dict[str, Any] = {}
    if text is not None:
        try:
            config = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return ModelPlace(None, "its config.toml could not be read")
    pid: object = None
    profiles = config.get("profiles")
    profile = profiles.get(config.get("profile")) if isinstance(profiles, dict) else None
    if isinstance(profile, dict):
        pid = profile.get("model_provider")
    pid = pid or config.get("model_provider") or "openai"
    if not isinstance(pid, str):
        return ModelPlace(None, "its model_provider could not be read")
    providers = config.get("model_providers")
    entry = providers.get(pid) if isinstance(providers, dict) else None
    base = entry.get("base_url") if isinstance(entry, dict) else None
    if isinstance(base, str):
        local = local_server(base)
        if local is not None:
            return ModelPlace(LOCAL_MODEL, local)
    return _provider(pid)


def _model_claude(home: Path, sign_in: SignIn | None, keys: tuple[str, ...]) -> ModelPlace:
    api = sign_in.provider if sign_in is not None else ""
    names = {"firstParty": "Anthropic", "bedrock": "Amazon Bedrock", "vertex": "Google Vertex AI"}
    return ModelPlace(PROVIDER_MODEL, names.get(api, api or "Anthropic"))


def _fixed(runs: str | None, by: str) -> ModelReader:
    def read(home: Path, sign_in: SignIn | None, keys: tuple[str, ...]) -> ModelPlace:
        return ModelPlace(runs, by)

    return read


CLAUDE_TERMS = (
    "Anthropic's terms restrict claude.ai login in third-party apps; "
    "an API key (ANTHROPIC_API_KEY) is the documented path."
)

HARNESSES: tuple[Harness, ...] = (
    Harness(
        "opencode",
        "OpenCode",
        "opencode",
        ("opencode", "acp"),
        _model_opencode,
        status=("auth", "list"),
        read_status=_read_opencode,
        keys=("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"),
    ),
    Harness("goose", "goose", "goose", ("goose", "acp"), _model_goose),
    Harness(
        "claude",
        "Claude Code",
        "claude",
        ("claude-agent-acp",),
        _model_claude,
        status=("auth", "status"),
        read_status=_read_claude,
        adapter_package="@agentclientprotocol/claude-agent-acp",
        keys=("ANTHROPIC_API_KEY",),
        note=CLAUDE_TERMS,
    ),
    Harness(
        "codex",
        "Codex",
        "codex",
        ("codex-acp",),
        _model_codex,
        status=("login", "status"),
        read_status=_read_codex,
        adapter_package="@agentclientprotocol/codex-acp",
        keys=("OPENAI_API_KEY", "CODEX_API_KEY"),
    ),
    Harness(
        "gemini",
        "Gemini CLI",
        "gemini",
        ("gemini", "--acp"),
        _fixed(PROVIDER_MODEL, "Google"),
        keys=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    ),
    Harness("cline", "Cline", "cline", ("cline", "--acp"), _fixed(None, "set in Cline's own configuration")),
    Harness(
        "fast-agent",
        "fast-agent",
        "fast-agent-acp",
        ("fast-agent-acp",),
        _fixed(None, "set by its --model option or its configuration"),
        version=None,
    ),
    Harness(
        "copilot",
        "GitHub Copilot CLI",
        "copilot",
        ("copilot", "--acp"),
        _fixed(PROVIDER_MODEL, "GitHub"),
        keys=("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"),
    ),
    Harness("kimi", "Kimi Code", "kimi", ("kimi", "acp"), _fixed(PROVIDER_MODEL, "Moonshot AI")),
    Harness(
        "qwen",
        "Qwen Code",
        "qwen",
        ("qwen", "--acp"),
        _fixed(PROVIDER_MODEL, "Qwen (Alibaba Cloud), unless set up for another provider"),
    ),
    Harness(
        "cursor",
        "Cursor",
        "cursor-agent",
        ("cursor-agent", "acp"),
        _fixed(PROVIDER_MODEL, "Cursor"),
        status=("status", "--format", "json"),
        read_status=_read_cursor,
        keys=("CURSOR_API_KEY",),
    ),
)
"""The harnesses the search knows, in the order it shows them. ACP commands from the ACP
registry, without flags that open more tools than the harness's default."""


# -- running -------------------------------------------------------------------


def probe_environment(keys: Iterable[str] = ()) -> dict[str, str]:
    """Return the environment a command runs with: the agent's trimmed set, ``keys``, the guard."""
    env = default_environment()
    for name in keys:
        value = os.environ.get(name)
        if value:
            env[name] = value
    env.update(GUARD_ENV)
    return env


def which(name: str, env: dict[str, str]) -> str | None:
    """Return where ``PATH`` in ``env`` finds ``name``; relative ``PATH`` entries are skipped."""
    dirs = [d for d in env.get("PATH", "").split(os.pathsep) if d and os.path.isabs(d)]
    if not dirs:
        return None
    return shutil.which(name, path=os.pathsep.join(dirs))


async def run(argv: list[str], *, env: dict[str, str], cwd: str, timeout: float) -> Ran:
    """Run ``argv`` with no input; kill its process group on timeout or cancellation."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
        cwd=cwd,
        **_spawn_kwargs(),
    )
    try:
        assert proc.stdout is not None and proc.stderr is not None
        out, err = await asyncio.wait_for(
            asyncio.gather(_read_capped(proc.stdout), _read_capped(proc.stderr)), timeout
        )
        code = await asyncio.wait_for(proc.wait(), timeout)
    except TimeoutError:
        await _kill(proc)
        return Ran(None)
    except BaseException:
        await _kill(proc)
        raise
    return Ran(code, out, err)


async def _read_capped(stream: asyncio.StreamReader) -> str:
    """Read ``stream`` to its end, keeping the first :data:`OUTPUT_LIMIT` bytes."""
    kept = bytearray()
    while chunk := await stream.read(65536):
        if len(kept) < OUTPUT_LIMIT:
            kept += chunk[: OUTPUT_LIMIT - len(kept)]
    return kept.decode("utf-8", errors="replace")


async def _kill(proc: asyncio.subprocess.Process) -> None:
    _signal_group(proc.pid, _SIGKILL)
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    with contextlib.suppress(Exception):
        await asyncio.shield(proc.wait())


async def resolve(name: str, *, env: dict[str, str], cwd: str, timeout: float) -> Resolved:
    """Return where ``name`` is and whether it may run, asking mise for a shim's real binary."""
    found = which(name, env)
    if found is None:
        return Resolved(None, False, "not installed")
    real = os.path.realpath(found)
    launcher = os.path.basename(real)
    if launcher in INSTALLING_LAUNCHERS:
        tool = INSTALLING_LAUNCHERS[launcher]
        return Resolved(None, True, f"managed by {tool}, which installs a tool on its first run: not run")
    if launcher == "mise":
        ran = await run([real, "which", name], env=env, cwd=cwd, timeout=timeout)
        via = (f"mise which {name}",)
        target = ran.out.strip().splitlines()[0] if ran.returncode == 0 and ran.out.strip() else ""
        if not target or not os.path.isabs(target) or not os.path.isfile(target):
            return Resolved(None, True, "through mise, not active: running it may install it", via)
        if os.path.basename(os.path.realpath(target)) == "mise":
            return Resolved(None, True, "mise names another shim: not run", via)
        return Resolved(target, True, via=via)
    if _fetches(real):
        return Resolved(None, True, "a script that may download a package (npx, uvx or pkgx): not run")
    return Resolved(real, True)


def _fetches(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(256)
    except OSError:
        return False
    return bool(FETCHING_SHEBANG.match(head.split(b"\n", 1)[0]))


def _first_line(ran: Ran) -> str:
    for line in (ran.out + "\n" + ran.err).splitlines():
        if line.strip():
            return line.strip()[:80]
    return ""


async def detect(harness: Harness, *, cwd: str, timeout: float = COMMAND_TIMEOUT_S) -> Finding:
    """Find ``harness`` and ask it its version and sign-in; never raises for a harness's fault."""
    keys = tuple(name for name in harness.keys if os.environ.get(name))
    env = probe_environment(keys)
    home = Path(env.get("HOME") or Path.home())
    finding = Finding(harness, FOUND, keys_set=keys)
    try:
        resolved = await resolve(harness.executable, env=env, cwd=cwd, timeout=timeout)
        finding.ran.extend(resolved.via)
        if resolved.path is None:
            finding.state = MISSING if not resolved.found else NOT_RUN
            finding.reason = resolved.reason
            return finding
        if harness.version is not None:
            finding.ran.append(" ".join((harness.executable, *harness.version)))
            ran = await run([resolved.path, *harness.version], env=env, cwd=cwd, timeout=timeout)
            if ran.returncode is None:
                finding.state = SLOW
                finding.reason = f"no answer within {timeout:.0f} s"
                return finding
            finding.version = _first_line(ran) if ran.returncode == 0 else ""
        if harness.status is not None and harness.read_status is not None:
            finding.ran.append(" ".join((harness.executable, *harness.status)))
            ran = await run([resolved.path, *harness.status], env=env, cwd=cwd, timeout=timeout)
            if ran.returncode is None:
                finding.sign_in = SignIn(None, f"no answer within {timeout:.0f} s")
            else:
                finding.sign_in = harness.read_status(ran)
        if harness.adapter is not None:
            adapter = await resolve(harness.adapter, env=env, cwd=cwd, timeout=timeout)
            finding.ran.extend(adapter.via)
            finding.adapter_found = adapter.path is not None
            if adapter.path is None:
                finding.adapter_reason = (
                    f"needs its ACP adapter {harness.adapter} (npm package {harness.adapter_package}), "
                    + ("which is not installed" if not adapter.found else adapter.reason)
                )
        finding.model = harness.model(home, finding.sign_in, keys)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # Boundary: one harness's check failing never stops the others.
        logger.exception("Find agents: checking %s failed", harness.id)
        finding.state = FAILED
        finding.reason = f"the check failed: {type(exc).__name__}"
    return finding


async def find_harnesses(
    on_found: Callable[[Finding], None] | None = None,
    *,
    harnesses: Iterable[Harness] = HARNESSES,
    timeout: float | None = None,
    concurrency: int = CONCURRENCY,
) -> list[Finding]:
    """Check every harness, ``concurrency`` at a time, calling ``on_found`` as each finishes."""
    limit = timeout if timeout is not None else COMMAND_TIMEOUT_S
    gate = asyncio.Semaphore(concurrency)
    with tempfile.TemporaryDirectory(prefix="haybale-agents-find-") as cwd:

        async def one(harness: Harness) -> Finding:
            async with gate:
                finding = await detect(harness, cwd=cwd, timeout=limit)
            if on_found is not None:
                on_found(finding)
            return finding

        return list(await asyncio.gather(*(one(h) for h in harnesses)))
