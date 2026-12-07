"""Find the programs Haywire has a recipe for on this machine: the Add dialog's list.

For each program it looks for the executable and asks the program its version and,
where the program has one, its own sign-in status command. A program that speaks ACP
through an adapter (Claude Code, Codex) also gets its adapter looked for; the adapter's
version, which its recipe was checked with, is read from the adapter's own
``package.json`` (a file, nothing run). It runs nothing else, and installs nothing:

- **npx and uvx are never run.** A program counts only when its executable is installed.
- **A mise shim runs only through the real binary** that ``mise which`` names (which
  installs nothing). A shim whose tool is not active is not run: mise's lazy tools
  install themselves on their first run. An executable that resolves to aqua or pkgx,
  or a script that starts through npx, uvx or pkgx, is not run either.
- **Every command runs with mise offline and its auto-install off**, in an empty
  temporary folder (never the project, whose own config could change what runs), with
  the environment the agent would get: the trimmed set, and the program's key variables
  the studio has.
- **Each command has a timeout**; on it, or when the search is cancelled, the command's
  whole process group is killed. Output beyond 64 KB is dropped.

It reads no credential file and keeps nothing of a status command's answer but whether
the program is signed in and how (never an account name or e-mail). It sends nothing
over the network itself; a program's own status command may (a token refresh, say).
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
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from acp.transports import default_environment

from haybale_agents.chat.profiles import AgentProfile
from haybale_agents.chat.recipes import RECIPES, Recipe
from haybale_agents.chat.session import _SIGKILL, _signal_group, _spawn_kwargs

logger = logging.getLogger(__name__)

COMMAND_TIMEOUT_S = 15.0
"""How long one version or status command may take. A cold Node CLI can take 7 s."""

CONCURRENCY = 4
"""How many programs are asked at once."""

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
    """Whether a program is signed in, by its own status command; never who."""

    signed_in: bool | None
    """``None``: the answer could not be read."""
    how: str = ""
    """The kind of sign-in (``claude.ai subscription``, ``API key``), never an account."""
    provider: str = ""
    """The provider the sign-in points at, where the status says (Claude's ``apiProvider``)."""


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


StatusReader = Callable[[Ran], SignIn]


@dataclass(frozen=True)
class ProgramSearch:
    """How the search finds a program Haywire has a recipe for: its CLI and its own commands."""

    recipe: Recipe
    """The program's recipe (``chat.recipes``): its id, label and ACP command."""
    executable: str
    """The program's CLI, asked for its version and sign-in."""
    version: tuple[str, ...] | None = ("--version",)
    """Arguments of its version command; ``None``: none is documented, so only its presence counts."""
    status: tuple[str, ...] | None = None
    """Arguments of its sign-in status command; ``None``: it has none."""
    read_status: StatusReader | None = None
    adapter_package: str = ""
    """The npm package of the ACP adapter, when the recipe's command runs one instead of the CLI."""
    keys: tuple[str, ...] = ()
    """Environment variables that sign it in; passed to the agent when the studio has them."""
    note: str = ""

    @property
    def id(self) -> str:
        """Return the program's recipe id; also the name a profile made from it gets."""
        return self.recipe.id

    @property
    def label(self) -> str:
        """Return the program's name, as its recipe gives it."""
        return self.recipe.label

    @property
    def adapter(self) -> str | None:
        """Return the adapter's executable, or ``None`` when the CLI speaks ACP itself."""
        first = self.recipe.command[0]
        return first if first != self.executable else None

    def commands(self) -> list[str]:
        """Return the commands the search may run for this program, as shown to the admin."""
        shown = []
        if self.version is not None:
            shown.append(" ".join((self.executable, *self.version)))
        if self.status is not None:
            shown.append(" ".join((self.executable, *self.status)))
        return shown


@dataclass
class Finding:
    """What the search found for one program."""

    program: ProgramSearch
    state: str
    reason: str = ""
    version: str = ""
    sign_in: SignIn | None = None
    adapter_found: bool | None = None
    """For a program with an adapter: whether the adapter is installed and may run."""
    adapter_reason: str = ""
    adapter_version: str = ""
    """The adapter's version, from its ``package.json``; empty when unknown."""
    keys_set: tuple[str, ...] = ()
    ran: list[str] = field(default_factory=list)
    """The commands that ran, as shown."""

    @property
    def ready(self) -> bool:
        """Return whether a profile made from this finding can start."""
        if self.state != FOUND:
            return False
        return self.program.adapter is None or bool(self.adapter_found)

    @property
    def why_not_ready(self) -> str:
        """Return why :attr:`ready` is false, in words; empty when it is true."""
        if self.ready:
            return ""
        if self.state != FOUND:
            return self.reason
        return self.adapter_reason

    @property
    def checked_version(self) -> str:
        """Return the version the recipe's check is about: the adapter's when there is one."""
        return self.adapter_version if self.program.adapter is not None else self.version

    @property
    def checked(self) -> bool:
        """Return whether Haywire checked the program's recipe with the version found."""
        return self.program.recipe.is_checked_version(self.checked_version)

    def profile(self, taken: Collection[str] = ()) -> AgentProfile:
        """Return the profile this finding suggests, under a name not in ``taken``: sandboxed."""
        name = _free_name(self.program.id, taken)
        return AgentProfile(
            name=name,
            label=self.program.label,
            principal=f"chat-{name}",
            program=self.program.id,
            sandboxed=True,
            env=self.keys_set,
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


def _plain(value: object) -> str:
    """Return ``value`` when it is a short plain word, otherwise nothing (never free text)."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9 ._-]{1,40}", value):
        return value
    return ""


# -- an adapter's version ---------------------------------------------------------


def _read_file(path: Path) -> str | None:
    try:
        with path.open("rb") as f:
            return f.read(OUTPUT_LIMIT).decode("utf-8", errors="replace")
    except OSError:
        return None


def package_version(executable: str, package: str) -> str:
    """Return the version in the ``package.json`` of npm package ``package`` that holds ``executable``.

    The executable is a link into the package (``bin``); its real file lies in the
    package's folder, at most a few folders down. Empty when no such file names the package.
    """
    folder = Path(os.path.realpath(executable)).parent
    for _ in range(6):
        text = _read_file(folder / "package.json")
        if text is not None:
            with contextlib.suppress(ValueError):
                data = json.loads(text)
                if isinstance(data, dict) and data.get("name") == package:
                    version = data.get("version")
                    return version if isinstance(version, str) and _plain(version) else ""
        if folder.parent == folder:
            break
        folder = folder.parent
    return ""


CLAUDE_TERMS = (
    "Anthropic's terms restrict claude.ai login in third-party apps; "
    "an API key (ANTHROPIC_API_KEY) is the documented path."
)

PROGRAMS: tuple[ProgramSearch, ...] = (
    ProgramSearch(
        RECIPES["opencode"],
        "opencode",
        status=("auth", "list"),
        read_status=_read_opencode,
        keys=("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"),
    ),
    ProgramSearch(
        RECIPES["claude"],
        "claude",
        status=("auth", "status"),
        read_status=_read_claude,
        adapter_package="@agentclientprotocol/claude-agent-acp",
        keys=("ANTHROPIC_API_KEY",),
        note=CLAUDE_TERMS,
    ),
    ProgramSearch(
        RECIPES["codex"],
        "codex",
        status=("login", "status"),
        read_status=_read_codex,
        adapter_package="@agentclientprotocol/codex-acp",
        keys=("OPENAI_API_KEY", "CODEX_API_KEY"),
    ),
    ProgramSearch(RECIPES["goose"], "goose"),
)
"""The programs Haywire has a recipe for, in the order the Add dialog lists them: every recipe
of :data:`RECIPES`, in its order (a test keeps the two in step)."""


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
    spawning = asyncio.ensure_future(
        asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=cwd,
            **_spawn_kwargs(),
        )
    )
    try:
        proc = await asyncio.shield(spawning)
    except asyncio.CancelledError:
        # Cancelled while the process starts: it may already run and have started its own
        # children. The event loop would kill only the process itself, so let the start
        # finish and kill the whole group.
        with contextlib.suppress(Exception):
            await _kill(await spawning)
        raise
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


async def detect(program: ProgramSearch, *, cwd: str, timeout: float = COMMAND_TIMEOUT_S) -> Finding:
    """Find ``program`` and ask it its version and sign-in; never raises for a program's fault."""
    keys = tuple(name for name in program.keys if os.environ.get(name))
    env = probe_environment(keys)
    finding = Finding(program, FOUND, keys_set=keys)
    try:
        resolved = await resolve(program.executable, env=env, cwd=cwd, timeout=timeout)
        finding.ran.extend(resolved.via)
        if resolved.path is None:
            finding.state = MISSING if not resolved.found else NOT_RUN
            finding.reason = resolved.reason
            return finding
        if program.version is not None:
            finding.ran.append(" ".join((program.executable, *program.version)))
            ran = await run([resolved.path, *program.version], env=env, cwd=cwd, timeout=timeout)
            if ran.returncode is None:
                finding.state = SLOW
                finding.reason = f"no answer within {timeout:.0f} s"
                return finding
            finding.version = _first_line(ran) if ran.returncode == 0 else ""
        if program.status is not None and program.read_status is not None:
            finding.ran.append(" ".join((program.executable, *program.status)))
            ran = await run([resolved.path, *program.status], env=env, cwd=cwd, timeout=timeout)
            if ran.returncode is None:
                finding.sign_in = SignIn(None, f"no answer within {timeout:.0f} s")
            else:
                finding.sign_in = program.read_status(ran)
        if program.adapter is not None:
            adapter = await resolve(program.adapter, env=env, cwd=cwd, timeout=timeout)
            finding.ran.extend(adapter.via)
            finding.adapter_found = adapter.path is not None
            if adapter.path is not None:
                finding.adapter_version = package_version(adapter.path, program.adapter_package)
            else:
                finding.adapter_reason = (
                    f"needs its ACP adapter {program.adapter} (npm package {program.adapter_package}), "
                    + ("which is not installed" if not adapter.found else adapter.reason)
                )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # Boundary: one program's check failing never stops the others.
        logger.exception("Add an agent: checking %s failed", program.id)
        finding.state = FAILED
        finding.reason = f"the check failed: {type(exc).__name__}"
    return finding


async def find_programs(
    on_found: Callable[[Finding], None] | None = None,
    *,
    programs: Iterable[ProgramSearch] = PROGRAMS,
    timeout: float | None = None,
    concurrency: int = CONCURRENCY,
) -> list[Finding]:
    """Check every program, ``concurrency`` at a time, calling ``on_found`` as each finishes."""
    limit = timeout if timeout is not None else COMMAND_TIMEOUT_S
    gate = asyncio.Semaphore(concurrency)
    with tempfile.TemporaryDirectory(prefix="haybale-agents-find-") as cwd:

        async def one(program: ProgramSearch) -> Finding:
            async with gate:
                finding = await detect(program, cwd=cwd, timeout=limit)
            if on_found is not None:
                on_found(finding)
            return finding

        return list(await asyncio.gather(*(one(h) for h in programs)))
