"""A chat: one agent process, its ACP session and its transcript.

The studio is the ACP *client*. It starts the profile's program in the profile's
folder, hands it the Farmhand bridge as its only MCP server, and advertises no file
or terminal capability, so whatever the agent does in the studio goes through the
bridge, capped by the profile's agent principal. A sandboxed profile (``chat.recipes``)
also gets the recipe's variables and session options, which turn the program's own
tools off. Permission requests become cards in the transcript and
wait for a person; nothing answers them automatically.

A chat holds one conversation (``chat.history``) at a time. Started on a stored one,
it picks up the agent's session: ``session/resume`` when the agent offers it, else
``session/load`` (its replay is dropped: the transcript is already shown), else a
fresh session, which the transcript marks.

An agent that offers a model choice (an ACP session config option of category
``model``) gets the profile's model once its session is open, and an admin can choose
another (:meth:`Chat.choose_model`). The agent's other options, its modes above all,
are never offered: a mode such as Codex's *full access* would undo a recipe.

Every method that changes the chat runs on the event loop that started it (the
studio's). Only :meth:`Chat.kill` may be called from any thread.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import json
import logging
import os
import shutil
import signal
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from importlib import metadata
from pathlib import Path
from typing import Any, cast

from acp import PROTOCOL_VERSION, RequestError, connect_to_agent, default_environment
from acp.interfaces import Client
from acp.schema import (
    AllowedOutcome,
    ClientCapabilities,
    DeniedOutcome,
    EnvVariable,
    FileSystemCapabilities,
    Implementation,
    McpServerStdio,
    PermissionOption,
    RequestPermissionResponse,
    TextContentBlock,
)

from haybale_agents.chat.access import principal_problem, read_principals
from haybale_agents.chat.history import Conversation, now
from haybale_agents.chat.profiles import AgentProfile, own_folder
from haybale_agents.chat.recipes import BRIDGE_SERVER_NAME, SESSION_TITLE, recipe_for, start_notice
from haybale_agents.chat.transcript import (
    AGENT,
    ANSWERED,
    CANCELLED,
    NOTICE,
    THOUGHT,
    WITHDRAWN,
    Entry,
    NoticeEntry,
    PermissionChoice,
    PermissionEntry,
    TextEntry,
    ToolEntry,
)
from haywire.api import VolumeError, library_storage_dir, volume_location

logger = logging.getLogger(__name__)

# Chat status.
STOPPED = "stopped"
STARTING = "starting"
READY = "ready"
RUNNING = "running"
FAILED = "failed"

PRINCIPAL_VARIABLE = "FARMHAND_PRINCIPAL"
AUTH_REQUIRED = -32000
"""ACP's error code for an agent that wants its user to sign in first."""

_STOP_REASONS = {
    "cancelled": ("Cancelled.", "info"),
    "max_tokens": ("The agent stopped: it reached its token limit.", "warning"),
    "max_turn_requests": ("The agent stopped: it reached its limit of requests for one turn.", "warning"),
    "refusal": ("The agent refused to go on.", "warning"),
}

_LOG_TAIL_LINES = 20
_LOG_TAIL_CHARS = 4000
_KILL_GRACE_S = 2.0
_BRIDGE_CHECK_S = 60.0
CANCEL_GRACE_S = 5.0
"""How long a turn the chat cancelled itself may take to end."""

RELIST_BRIDGE = {
    "@agentclientprotocol/claude-agent-acp": f"/mcp reconnect {BRIDGE_SERVER_NAME}",
}
"""Agents that read the bridge's tools once, as the session opens, by the name they give
in ``initialize``; and the prompt that makes them connect again.

The bridge may answer that first read before it has reached the studio, with its own two
tools only (going-haywire/haywire#328). It then announces the studio's tools with
``list_changed``, which these agents ignore for the servers of a new session, but follow
after a reconnect. The chat sends the prompt once a session is open and shows nothing of
it; the adapter handles it itself, without the model."""

MODEL_CATEGORY = "model"


@dataclass(frozen=True)
class StartNote:
    """A line about the agent's last start: shown above the prompt, never stored.

    What a start found (the recipe, the version, the folder, a model it no longer
    offers) is about the agent, not the conversation, so it stays out of the transcript.
    A break in what the agent knows of the conversation goes into the transcript instead.
    """

    text: str
    tone: str = "info"


@dataclass(frozen=True)
class ModelChoice:
    """The models an agent offers for its session, and the one it uses."""

    config_id: str
    """The id of the agent's config option."""
    current: str
    choices: tuple[tuple[str, str], ...]
    """``(value, label)`` pairs, as the agent offers them."""

    def label(self, value: str) -> str:
        """Return the label of ``value``, or ``value`` itself when the agent offers no such model."""
        return next((name for v, name in self.choices if v == value), value)

    def offers(self, value: str) -> bool:
        """Return whether ``value`` is one of the choices."""
        return any(v == value for v, _ in self.choices)


def model_choice(options: Any) -> ModelChoice | None:
    """Return the model choice among an agent's session config options, or ``None``."""
    for option in options or ():
        if getattr(option, "type", None) != "select" or getattr(option, "category", None) != MODEL_CATEGORY:
            continue
        choices: list[tuple[str, str]] = []
        for item in option.options or ():
            if hasattr(item, "group"):
                choices += [(o.value, f"{item.name} · {o.name}") for o in item.options]
            else:
                choices.append((item.value, item.name))
        return ModelChoice(config_id=option.id, current=option.current_value, choices=tuple(choices))
    return None


class ChatBusy(RuntimeError):
    """The chat cannot take this now: it is not started, or a turn is running."""


class StartError(Exception):
    """Starting the agent failed for a reason the user can act on."""


# -- notifications the client does not know ----------------------------------

METHOD_NOT_FOUND = -32601


class _UnknownNotifications(logging.Filter):
    """Drop the SDK's error for a notification no client method handles; log it at debug.

    An agent may send notifications beyond the stable protocol (claude-agent-acp's
    ``auth/status_update``). JSON-RPC says to ignore an unknown notification, but the SDK
    logs each one as an error with a traceback, which reads as a failure.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        if (
            str(record.msg).startswith("Unhandled error while handling notification")
            and isinstance(exc, RequestError)
            and exc.code == METHOD_NOT_FOUND
        ):
            logger.debug("an agent sent a notification no client method handles: %s", record.args)
            return False
        return True


_ACP_LOGGER = logging.getLogger("acp.connection")
for _old in [f for f in _ACP_LOGGER.filters if type(f).__name__ == "_UnknownNotifications"]:
    _ACP_LOGGER.removeFilter(_old)  # a hot reload's earlier class
_ACP_LOGGER.addFilter(_UnknownNotifications())


# -- processes --------------------------------------------------------------

_LIVE_GROUPS: set[int] = set()
"""Process groups of agents still running, killed when the studio's interpreter exits.

The studio does not disable app states on shutdown, so this is the only cleanup
on a normal exit; a studio killed outright closes the agent's stdin, and an ACP
agent exits on that.
"""


def _spawn_kwargs() -> dict[str, Any]:
    """Start the agent in a session (and so a process group) of its own, so a kill reaches what it started.

    ``start_new_session``, not ``process_group``: the studio runs on uvloop, whose
    ``subprocess_exec`` refuses ``process_group``. The agent also loses the studio's
    controlling terminal, which a stdio agent never needs.
    """
    return {"start_new_session": True} if os.name == "posix" else {}


def _signal_group(pid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        if os.name == "posix":
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)


_SIGKILL = getattr(signal, "SIGKILL", signal.SIGTERM)


@atexit.register
def _kill_live_groups() -> None:
    for pid in list(_LIVE_GROUPS):
        _signal_group(pid, _SIGKILL)


def _library_version() -> str:
    try:
        return metadata.version("haybale-agents")
    except metadata.PackageNotFoundError:
        return "0"


def bridge_command(project_root: Path, principal: str) -> list[str]:
    """Return the command that starts the Farmhand bridge for ``project_root``.

    The project's own environment, as its ``.mcp.json`` starts the bridge for a terminal
    program (``uv run --frozen haywire farmhand bridge``), with ``--directory``
    because an agent starts its MCP servers in its own folder. Otherwise the studio's
    interpreter, while it still exists: a studio run from a temporary uv environment
    outlives the environment's folder.

    Raises:
        StartError: If neither is available.
    """
    args = ["farmhand", "bridge", "--project", str(project_root), "--principal", principal]
    uv = shutil.which("uv")
    if uv is not None and (project_root / "pyproject.toml").is_file():
        return [uv, "--directory", str(project_root), "run", "--frozen", "--quiet", "haywire", *args]
    if Path(sys.executable).is_file():
        return [sys.executable, "-m", "haywire_studio", *args]
    raise StartError(
        "Found no way to start the Farmhand bridge: the project has no pyproject.toml or uv is not "
        f"on the studio's PATH, and the studio's interpreter {sys.executable} is gone."
    )


def program_command(profile: AgentProfile) -> list[str]:
    """Return the command line that starts ``profile``'s program, its executable found on ``PATH``.

    Raises:
        StartError: If Haywire has no recipe for its program, or the executable is not on ``PATH``.
    """
    command = list(profile.argv)
    if not command:
        raise StartError(f"Haywire has no recipe for the program {profile.program!r}.")
    found = shutil.which(command[0])
    if found is None:
        raise StartError(f"{command[0]!r} is not on the studio's PATH.")
    command[0] = found
    return command


def program_environment(profile: AgentProfile) -> tuple[dict[str, str], list[str]]:
    """Return the environment ``profile``'s program starts with, and the named variables the studio lacks.

    The SDK's trimmed set (``HOME``, ``PATH``, ``USER``…), the variables the profile
    names, and a sandboxed profile's recipe variables. Nothing else of the studio's.

    Raises:
        StartError: If the recipe cannot be prepared.
    """
    env = default_environment()
    missing = []
    for name in profile.env:
        value = os.environ.get(name)
        if value is None:
            missing.append(name)
        else:
            env[name] = value
    recipe = recipe_for(profile)
    if recipe is not None:
        try:
            env.update(recipe.environment(profile))
        except OSError as exc:
            raise StartError(f"Haywire's {recipe.label} recipe could not be prepared: {exc}") from exc
    return env, missing


def session_meta(profile: AgentProfile) -> dict[str, Any]:
    """Return the ``_meta`` of every request that opens a session for ``profile``: its recipe's, if any."""
    recipe = recipe_for(profile)
    return dict(recipe.meta) if recipe is not None else {}


def own_folder_made(profile: AgentProfile) -> Path:
    """Return ``profile``'s own folder, made if missing.

    Raises:
        StartError: If it cannot be made.
    """
    folder = own_folder(profile.name)
    try:
        folder.mkdir(parents=True, exist_ok=True)  # again, if someone removed it
    except OSError as exc:
        raise StartError(f"The agent's own folder {folder} cannot be made: {exc}") from exc
    return folder


def _content_text(content: Any) -> str:
    """Return the text of a content block, or a short placeholder for other kinds."""
    kind = getattr(content, "type", None)
    if kind == "text":
        return str(getattr(content, "text", ""))
    if kind == "resource_link":
        return f"[{getattr(content, 'name', None) or getattr(content, 'uri', 'link')}]"
    return f"[{kind or 'content'}]"


def _tool_kind(value: Any) -> str | None:
    return None if value is None else str(value)


class _ChatClient:
    """The ACP client handler for one chat: only updates and permission requests.

    It implements no ``fs/*`` or ``terminal/*`` method, so an agent that calls one
    anyway gets *method not found*. ``session_update`` records the update before its
    first ``await``: the SDK runs each notification in its own task, and that keeps
    the chunks in the order they arrived.
    """

    def __init__(self, chat: Chat) -> None:
        self._chat = chat

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        self._chat._apply_update(update)

    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[PermissionOption], **kwargs: Any
    ) -> RequestPermissionResponse:
        return await self._chat._ask_permission(tool_call, options)


class Chat:
    """One conversation with one agent process.

    Args:
        chat_id: The chat's id; signals name it.
        profile: The agent to start.
        project_root: The project whose studio the bridge connects to; ``None`` when no
            project is open, which keeps the agent from starting.
        notify: Called with ``chat_id`` after every change.
        conversation: The conversation it shows; ``None`` makes a new one on start.
        checkpoint: Called with ``chat_id`` when the conversation should be stored now
            (a turn ended, the agent stopped).
        model_chosen: Called with ``chat_id`` and the model's value once the agent took
            a model an admin chose; may raise ``ValueError`` (a ``ProfileError``).
        log_dir: Where the agent's stderr goes, one file per profile.
        start_timeout: Seconds ``initialize`` and ``session/new`` may take each.
        check_bridge: Check that the bridge's command runs before starting the agent.
    """

    def __init__(
        self,
        chat_id: str,
        profile: AgentProfile,
        *,
        project_root: Path | None,
        notify: Callable[[str], None],
        conversation: Conversation | None = None,
        checkpoint: Callable[[str], None] | None = None,
        model_chosen: Callable[[str, str], None] | None = None,
        log_dir: Path | None = None,
        start_timeout: float = 120.0,
        check_bridge: bool = True,
    ) -> None:
        self.id = chat_id
        self.profile = profile
        self.project_root = project_root
        self.conversation: Conversation | None = None
        """The conversation shown; ``None`` while an admin picks one."""
        self.entries: list[Entry] = []
        """The conversation's entries (the same list)."""
        self.picked_up: bool | None = None
        """After a start: whether the agent picked up the conversation's session."""
        self.status = STOPPED
        self.cancelling = False
        self.agent_name: str | None = None
        """The agent's name and version from ``initialize``, once started."""
        self.cwd: Path | None = None
        """The folder the agent started in."""
        self.started_by: str | None = None
        self.session_id: str | None = None
        self.model: ModelChoice | None = None
        """The models the agent offers for its session; ``None`` when it offers no choice."""
        self.model_refusals = 0
        """How often the agent refused a model an admin chose: the menu shows its model again."""
        self.start_notes: list[StartNote] = []
        """What the last start found, while the agent runs or after it failed to start."""
        self.starts = 0
        """How often the agent started: a session that dismissed one start's notes sees the next's."""
        self._notify_cb = notify
        self._log_dir = log_dir
        self._start_timeout = start_timeout
        self._check_bridge_first = check_bridge
        self._conn: Any = None
        self._proc: asyncio.subprocess.Process | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._tools: dict[str, ToolEntry] = {}
        self._waiting: dict[str, asyncio.Future[str | None]] = {}
        self._last_text: TextEntry | None = None
        self._disposed = False
        self._checkpoint_cb = checkpoint
        self._model_chosen_cb = model_chosen
        self._drop_replay = False
        """After ``session/load``: drop the agent's replay until the next prompt."""
        self._quiet = False
        """While the chat's own prompt runs (:data:`RELIST_BRIDGE`): show none of its updates."""
        if conversation is not None:
            self._use(conversation)

    # -- reading -------------------------------------------------------------

    @property
    def busy(self) -> bool:
        """Return whether a turn is running."""
        return self.status == RUNNING

    @property
    def alive(self) -> bool:
        """Return whether the agent process is starting or running."""
        return self.status in (STARTING, READY, RUNNING)

    def open_permissions(self) -> list[PermissionEntry]:
        """Return the permission requests that wait for a person."""
        return [e for e in self.entries if isinstance(e, PermissionEntry) and e.is_open]

    @property
    def log_path(self) -> Path:
        """Return the file the agent's stderr goes to."""
        folder = self._log_dir if self._log_dir is not None else library_storage_dir(__name__) / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{self.profile.name}.log"

    # -- actions (on the event loop) -----------------------------------------

    def start(self, *, by: str | None = None, then_send: str | None = None) -> None:
        """Start the agent and open a session; does nothing while one is alive.

        Without a conversation the chat makes a new one first.

        Args:
            by: Who starts it; ``None`` when authentication is off.
            then_send: A prompt to send as soon as the session is open.
        """
        if self.alive:
            return
        if self.conversation is None:
            self._use(self._new_conversation())
        self.started_by = by
        self._spawn(self._run_start(then_send, by))

    def open(self, conversation: Conversation | None, *, by: str | None = None) -> None:
        """Show ``conversation`` (``None``: a new one) and start the agent on it.

        A running agent stops first; the conversation it had stays stored.

        Raises:
            ChatBusy: If the agent is starting.
        """
        if self.status == STARTING:
            raise ChatBusy("The agent is starting; wait until it is ready.")
        target = conversation if conversation is not None else self._new_conversation()
        if self.alive or self._proc is not None:
            self._spawn(self._run_switch(target, by))
            return
        self._use(target)
        self._changed()
        self.start(by=by)

    def close_conversation(self) -> None:
        """Stop the agent and show no conversation: the tab goes back to the picker."""
        self._spawn(self._run_close_conversation())

    def send(self, text: str, *, by: str | None = None) -> None:
        """Send ``text`` as a prompt; the answer streams into the transcript.

        Raises:
            ChatBusy: If the agent is not ready or a turn is running.
        """
        if self.status != READY:
            raise ChatBusy("The agent is busy." if self.status == RUNNING else "The agent is not started.")
        text = text.strip()
        if not text:
            return
        self._append(TextEntry(kind="user", text=text, by=by))
        self._last_text = None
        self._drop_replay = False
        self.status = RUNNING
        self.cancelling = False
        self._changed()
        self._spawn(self._run_prompt(text))

    def cancel(self) -> None:
        """Ask the agent to stop the running turn (``session/cancel``).

        Every open permission request is answered *cancelled* at once, as ACP requires.
        """
        if self.status != RUNNING or self.cancelling:
            return
        self.cancelling = True
        self._close_permissions(CANCELLED)
        self._changed()
        conn, session_id = self._conn, self.session_id
        if conn is not None and session_id is not None:
            self._spawn(conn.cancel(session_id=session_id))

    def answer(self, entry_id: str, option_id: str, *, by: str | None = None) -> None:
        """Answer permission request ``entry_id`` with one of the agent's options.

        Raises:
            KeyError: If no open request has that id, or it offers no such option.
        """
        entry = next((e for e in self.open_permissions() if e.id == entry_id), None)
        future = self._waiting.get(entry_id)
        if entry is None or future is None:
            raise KeyError(entry_id)
        if option_id not in {o.option_id for o in entry.options}:
            raise KeyError(option_id)
        entry.state = ANSWERED
        entry.chosen = option_id
        entry.answered_by = by
        entry.touch()
        if not future.done():
            future.set_result(option_id)
        self._changed()

    def choose_model(self, value: str, *, by: str | None = None) -> None:
        """Ask the agent to use model ``value`` (``session/set_config_option``) from its next turn.

        Raises:
            ChatBusy: If no session is open.
            KeyError: If the agent offers no such model.
        """
        model = self.model
        if self.status not in (READY, RUNNING) or self._conn is None or self.session_id is None:
            raise ChatBusy("The agent is not started.")
        if model is None or not model.offers(value):
            raise KeyError(value)
        if value != model.current:
            self._spawn(self._run_choose_model(value, by))

    def stop(self) -> None:
        """Stop the agent: close its input, then terminate its process group if it lingers."""
        if self._proc is None and not self.alive:
            return
        self._spawn(self._run_stop())

    def kill(self) -> None:
        """Kill the agent's process group now; safe from any thread (``on_disable``).

        The chat sends no more changes afterwards.
        """
        self._disposed = True
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        pid = proc.pid
        _signal_group(pid, signal.SIGTERM)
        timer = threading.Timer(_KILL_GRACE_S, self._kill_if_alive, args=(pid,))
        timer.daemon = True
        timer.start()

    def mute(self) -> None:
        """Send no more changes; for a chat that was closed while its agent stops."""
        self._disposed = True

    async def wait_idle(self, timeout: float | None = None) -> None:
        """Wait until no task of this chat is running (tests, shutdown).

        Waits on the unfinished tasks only: a finished task stays in ``_tasks`` until its
        done callback runs, and waiting on it again would complete at once without
        yielding, so that callback would never run (#27).

        Raises:
            TimeoutError: after ``timeout`` seconds, naming the tasks still running.
        """
        deadline = None if timeout is None else asyncio.get_running_loop().time() + timeout
        while running := [task for task in self._tasks if not task.done()]:
            left = None if deadline is None else deadline - asyncio.get_running_loop().time()
            if left is not None and left <= 0:
                names = ", ".join(sorted(task.get_name() for task in running))
                raise TimeoutError(f"chat {self.id}: still running after {timeout:g} s: {names}")
            await asyncio.wait(running, timeout=left)

    # -- starting --------------------------------------------------------------

    async def _run_start(self, then_send: str | None, by: str | None) -> None:
        self.status = STARTING
        self.agent_name = None
        self.session_id = None
        self.picked_up = None
        self.model = None
        self.start_notes = []
        self.starts += 1
        self._changed()
        try:
            await self._start()
            if then_send and self.status == READY:
                self.send(then_send, by=by)
        except StartError as exc:
            await self._fail(str(exc))
        except (ConnectionError, OSError, RequestError) as exc:
            await self._fail(f"The agent did not start: {exc}")
        except TimeoutError:
            await self._fail(f"The agent did not answer within {self._start_timeout:.0f} s.")
        except Exception as exc:
            # Boundary: whatever went wrong, the chat must not stay at "Starting…".
            logger.exception("chat %s: the agent did not start", self.id)
            await self._fail(f"The agent did not start: {type(exc).__name__}: {exc}")

    async def _start(self) -> None:
        problem = principal_problem(self.profile, read_principals())
        if problem is not None:
            raise StartError(problem)
        command = self._command()
        cwd = self._starting_folder()
        bridge = self._bridge_server()
        env, missing = self._environment()
        if missing:
            self._note(
                f"Not set in the studio's environment, so not passed: {', '.join(missing)}", "warning"
            )
        if self._check_bridge_first:
            await self._check_bridge(bridge, env)
        with self.log_path.open("ab") as log:
            proc = await asyncio.create_subprocess_exec(
                command[0],
                *command[1:],
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=log,
                env=env,
                cwd=str(cwd),
                **_spawn_kwargs(),
            )
        assert proc.stdin is not None and proc.stdout is not None
        self._proc = proc
        self.cwd = cwd
        _LIVE_GROUPS.add(proc.pid)
        self._spawn(self._watch_exit(proc))
        recipe = recipe_for(self.profile)
        names_session = recipe is not None and recipe.names_session
        conn = connect_to_agent(
            cast(Client, _ChatClient(self)),
            proc.stdin,
            proc.stdout,
            use_unstable_protocol=names_session,  # session/set_title is not stable ACP yet
        )
        self._conn = conn
        init = await asyncio.wait_for(
            conn.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=ClientCapabilities(
                    fs=FileSystemCapabilities(read_text_file=False, write_text_file=False), terminal=False
                ),
                client_info=Implementation(
                    name="haybale-agents", title="Haywire", version=_library_version()
                ),
            ),
            self._start_timeout,
        )
        if init.protocol_version != PROTOCOL_VERSION:
            raise StartError(
                f"The agent speaks ACP version {init.protocol_version}; this studio speaks {PROTOCOL_VERSION}."
            )
        info = init.agent_info
        if info is not None:
            self.agent_name = " ".join(part for part in (info.title or info.name, info.version) if part)
        identity = info.name if info is not None else None
        if recipe is not None and not recipe.sandboxes(identity):
            started = f"{info.title or info.name}" if info is not None else "an agent that gives no name"
            raise StartError(
                f"This command started {started}, not {recipe.label}: Haywire's {recipe.label} "
                f"recipe would turn nothing off, so it cannot be sandboxed. Point its path at "
                f"{recipe.label}'s {recipe.command[0]}, or make the agent Open."
            )
        session_id, why_not = await self._pick_up(conn, init, identity, cwd, bridge)
        if session_id is None:
            try:
                session = await asyncio.wait_for(
                    conn.new_session(cwd=str(cwd), mcp_servers=[bridge], **self._session_meta()),
                    self._start_timeout,
                )
            except RequestError as exc:
                if exc.code == AUTH_REQUIRED:
                    methods = ", ".join(m.name for m in init.auth_methods or []) or "its own login"
                    raise StartError(
                        f"{self.profile.label} wants you to sign in first ({methods}). "
                        "Sign in with the agent in a terminal, then start it again."
                    ) from exc
                raise StartError(f"The agent refused to open a session: {exc}") from exc
            session_id = session.session_id
            self.model = model_choice(session.config_options)
        if names_session and not await self._name_session(conn, session_id):
            raise StartError(
                f"{self.profile.label} did not take a title for the conversation, so it would name "
                "it itself, in a side thread with your own settings for it, shell included: the "
                "recipe does not reach that thread. Update it, or make the agent Open."
            )
        relist = RELIST_BRIDGE.get(identity or "")
        unlisted = relist is not None and not await self._relist_bridge(conn, session_id, relist)
        model_notice = await self._ask_for_model(conn, session_id)
        self.session_id = session_id
        self.picked_up = why_not is None and self._has_history()
        conversation = self.conversation
        if conversation is not None:
            conversation.session_id = session_id
            conversation.agent_name = identity
            conversation.agent_info = self.agent_name
            conversation.cwd = str(cwd)
        self.status = READY
        if why_not is not None:
            self._notice(
                f"The agent starts fresh and does not know the conversation above: {why_not}.", "warning"
            )
        elif self.picked_up:
            self._note("The agent picked up the conversation where it left off.")
        notice, tone = start_notice(
            self.profile, info.name if info is not None else None, info.version if info is not None else None
        )
        self._note(notice, tone)
        if unlisted:
            self._note(
                f"{self.profile.label} may not see the studio's tools: reconnecting it to the Farmhand "
                f"bridge failed. Send {relist} to try again.",
                "warning",
            )
        if model_notice is not None:
            self._note(*model_notice)
        by_text = f" (started by {self.started_by})" if self.started_by else ""
        self._note(f"{self.agent_name or self.profile.label} is ready, in {cwd}{by_text}.")
        self._checkpoint()

    async def _relist_bridge(self, conn: Any, session_id: str, command: str) -> bool:
        """Send ``command`` and show nothing of it; return whether the agent took it.

        See :data:`RELIST_BRIDGE`.
        """
        self._quiet = True
        turn = asyncio.ensure_future(
            conn.prompt(session_id=session_id, prompt=[TextContentBlock(type="text", text=command)])
        )
        try:
            await asyncio.wait_for(asyncio.shield(turn), self._start_timeout)
        except (RequestError, TimeoutError) as exc:
            logger.info("chat %s: the agent did not reconnect the bridge: %s", self.id, exc)
            if not turn.done():
                # The turn goes on in the agent: end it before the chat counts as ready.
                with contextlib.suppress(Exception):
                    await conn.cancel(session_id=session_id)
                    await asyncio.wait_for(turn, CANCEL_GRACE_S)
                turn.cancel()
            return False
        finally:
            self._quiet = False
        return True

    async def _ask_for_model(self, conn: Any, session_id: str) -> tuple[str, str] | None:
        """Ask the agent for the profile's model; return a notice about it, if any."""
        wanted, model = self.profile.model, self.model
        if wanted is None or model is None or wanted == model.current:
            return None
        if not model.offers(wanted):
            return (
                f"{self.profile.label} no longer offers the model {wanted}; it uses "
                f"{model.label(model.current)}.",
                "warning",
            )
        try:
            response = await asyncio.wait_for(
                conn.set_config_option(config_id=model.config_id, session_id=session_id, value=wanted),
                self._start_timeout,
            )
        except (RequestError, TimeoutError) as exc:
            return (f"{self.profile.label} did not switch to the model {wanted}: {exc}", "warning")
        self.model = model_choice(response.config_options) or replace(model, current=wanted)
        return None

    async def _run_choose_model(self, value: str, by: str | None) -> None:
        model, conn, session_id = self.model, self._conn, self.session_id
        if model is None or conn is None or session_id is None:
            return
        try:
            response = await conn.set_config_option(
                config_id=model.config_id, session_id=session_id, value=value
            )
        except (RequestError, ConnectionError, OSError) as exc:
            self.model_refusals += 1
            self._notice(f"The agent did not switch to the model {model.label(value)}: {exc}", "warning")
            return
        self.model = model_choice(response.config_options) or replace(model, current=value)
        by_text = f" (by {by})" if by else ""
        self._notice(f"The model is now {self.model.label(self.model.current)}{by_text}.")
        if self._model_chosen_cb is not None and not self._disposed:
            try:
                self._model_chosen_cb(self.id, value)
            except ValueError as exc:  # ProfileError
                self._notice(
                    f"The agent switched, but its profile could not remember the model: {exc}", "warning"
                )
        self._checkpoint()

    async def _name_session(self, conn: Any, session_id: str) -> bool:
        """Give the session its title; return whether the agent took it.

        Codex names an untitled session in a side thread that runs with the user's own
        Codex settings, not the recipe's: with a title it starts none.
        """
        try:
            await asyncio.wait_for(
                conn.set_session_title(session_id=session_id, title=SESSION_TITLE), self._start_timeout
            )
        except (RequestError, TimeoutError) as exc:
            logger.info("chat %s: the agent took no title: %s", self.id, exc)
            return False
        return True

    async def _pick_up(
        self, conn: Any, init: Any, identity: str | None, cwd: Path, bridge: McpServerStdio
    ) -> tuple[str | None, str | None]:
        """Pick up the conversation's session; return its id, or ``None`` and why not.

        Returns ``(None, None)`` for a conversation with nothing to pick up.
        """
        conversation = self.conversation
        if conversation is None or not self._has_history():
            return None, None
        session_id = conversation.session_id
        if session_id is None:
            return None, "no session of the agent was open before"
        if conversation.agent_name is not None and conversation.agent_name != identity:
            return None, f"the conversation was had with {conversation.agent_name}"
        caps = init.agent_capabilities
        sessions = caps.session_capabilities if caps is not None else None
        try:
            if sessions is not None and sessions.resume is not None:
                resumed = await asyncio.wait_for(
                    conn.resume_session(
                        session_id=session_id, cwd=str(cwd), mcp_servers=[bridge], **self._session_meta()
                    ),
                    self._start_timeout,
                )
                self.model = model_choice(getattr(resumed, "config_options", None))
                return session_id, None
            if caps is not None and caps.load_session:
                self._drop_replay = True
                loaded = await asyncio.wait_for(
                    conn.load_session(
                        session_id=session_id, cwd=str(cwd), mcp_servers=[bridge], **self._session_meta()
                    ),
                    self._start_timeout,
                )
                self.model = model_choice(getattr(loaded, "config_options", None))
                return session_id, None
        except RequestError as exc:
            self._drop_replay = False
            return None, f"it could not pick up its session ({exc})"
        return (
            None,
            "this agent cannot pick up a session (it offers neither session/resume nor session/load)",
        )

    def _has_history(self) -> bool:
        conversation = self.conversation
        return conversation is not None and conversation.said_anything

    def _command(self) -> list[str]:
        return program_command(self.profile)

    def _starting_folder(self) -> Path:
        """Return the folder the agent starts in: its own, made if missing, or its volume's."""
        key = self.profile.volume_key
        if key is None:
            return own_folder_made(self.profile)
        try:
            location = volume_location(key)
        except (VolumeError, ValueError) as exc:
            raise StartError(f"The agent's volume {key} has a problem: {exc}") from exc
        if not location.is_dir():
            # A volume's folder is a person's choice: on a drive that is not mounted, making it
            # would leave a stray folder on the mount point.
            raise StartError(f"The agent's volume {key} points to {location}, which is missing.")
        return location

    def _bridge_server(self) -> McpServerStdio:
        if self.project_root is None:
            raise StartError("No project is open, so the Farmhand bridge has no studio to reach.")
        principal = self.profile.principal
        command = bridge_command(self.project_root, principal)
        return McpServerStdio(
            name=BRIDGE_SERVER_NAME,
            command=command[0],
            args=command[1:],
            env=[
                EnvVariable(name=PRINCIPAL_VARIABLE, value=principal),
                EnvVariable(name="HOME", value=str(Path.home())),
            ],
        )

    async def _check_bridge(self, bridge: McpServerStdio, env: dict[str, str]) -> None:
        """Run the bridge's command with ``--help``, so a bridge that cannot start fails here.

        An agent reports a failed MCP server only in its own log, never over ACP, so
        without this check the chat would start an agent that cannot see the studio.
        """
        bridge_env = {**env, **{var.name: var.value for var in bridge.env}}
        try:
            proc = await asyncio.create_subprocess_exec(
                bridge.command,
                *bridge.args,
                "--help",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                env=bridge_env,
                cwd=str(self.project_root),
            )
        except OSError as exc:
            raise StartError(f"The Farmhand bridge does not start ({bridge.command}): {exc}") from exc
        try:
            _, err = await asyncio.wait_for(proc.communicate(), _BRIDGE_CHECK_S)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise StartError(f"The Farmhand bridge did not start within {_BRIDGE_CHECK_S:.0f} s.") from None
        if proc.returncode != 0:
            tail = err.decode("utf-8", errors="replace").strip().splitlines()[-3:]
            raise StartError(
                f"The Farmhand bridge does not start (exit {proc.returncode}): {' '.join(tail) or bridge.command}"
            )

    def _environment(self) -> tuple[dict[str, str], list[str]]:
        """Return the agent's environment and the named variables the studio does not have.

        The SDK's trimmed set (``HOME``, ``PATH``, ``USER``…), the variables the
        profile names, and ``FARMHAND_PRINCIPAL``. Nothing else of the studio's.
        """
        env, missing = program_environment(self.profile)
        env[PRINCIPAL_VARIABLE] = self.profile.principal
        return env, missing

    def _session_meta(self) -> dict[str, Any]:
        """Return the ``_meta`` of every request that opens a session: the recipe's, if any.

        Repeated on ``session/resume`` and ``session/load``: an agent may read it only
        from the request that opens the session it serves.
        """
        return session_meta(self.profile)

    async def _fail(self, message: str) -> None:
        if self.status == STOPPED:
            return  # stopped by a person while it started; ``stop`` said so
        proc = self._proc
        await self._shutdown()
        self.status = FAILED
        self._notice(message, "error", detail=self._log_tail() if proc is not None else None)
        self._checkpoint()

    # -- a turn ---------------------------------------------------------------

    async def _run_prompt(self, text: str) -> None:
        conn, session_id = self._conn, self.session_id
        if conn is None or session_id is None:
            return
        try:
            response = await conn.prompt(
                session_id=session_id, prompt=[TextContentBlock(type="text", text=text)]
            )
        except RequestError as exc:
            self._notice(f"The agent answered with an error: {exc}", "error")
        except ConnectionError:
            return  # the exit watcher reports it
        except Exception as exc:
            # Boundary: whatever went wrong, the turn ends and the chat says so.
            logger.exception("chat %s: the turn failed", self.id)
            self._notice(f"The turn failed: {type(exc).__name__}: {exc}", "error")
        else:
            reason = str(response.stop_reason)
            if reason == "cancelled" and not self.cancelling:
                # Nobody pressed Cancel: the agent ended the turn itself, e.g. after a rejection.
                self._notice("The agent ended the turn.")
            elif reason in _STOP_REASONS:
                message, tone = _STOP_REASONS[reason]
                self._notice(message, tone)
        finally:
            if self.status == RUNNING:
                self.status = READY
            self.cancelling = False
            self._last_text = None
            self._close_permissions(CANCELLED)
            self._changed()
            self._checkpoint()

    def _apply_update(self, update: Any) -> None:
        kind = getattr(update, "session_update", None)
        if kind == "config_option_update":
            self.model = model_choice(update.config_options)
            self._changed()
            return
        if self._quiet:
            return  # the chat's own prompt: nothing of it is shown
        if kind == "session_info_update":
            title = getattr(update, "title", None)
            conversation = self.conversation
            if title == SESSION_TITLE:
                return  # the echo of the title a recipe gave it: the conversation keeps its name
            if conversation is not None and isinstance(title, str) and title.strip():
                conversation.agent_title = title.strip()[:120]
                self._changed()
            return
        if self._drop_replay:
            return  # the replay of session/load: the transcript already shows it
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            self._append_text(
                AGENT if kind == "agent_message_chunk" else THOUGHT, _content_text(update.content)
            )
        elif kind == "tool_call":
            entry = ToolEntry(
                tool_call_id=update.tool_call_id,
                title=update.title or "",
                tool_kind=_tool_kind(update.kind),
                status=update.status,
                raw_input=update.raw_input,
                raw_output=update.raw_output,
            )
            self._tools[entry.tool_call_id] = entry
            self._append(entry)
            self._last_text = None
        elif kind == "tool_call_update":
            tool = self._tools.get(update.tool_call_id)
            if tool is None:
                tool = ToolEntry(tool_call_id=update.tool_call_id)
                self._tools[tool.tool_call_id] = tool
                self._append(tool)
                self._last_text = None
            for name, value in (
                ("title", update.title),
                ("tool_kind", _tool_kind(update.kind)),
                ("status", update.status),
                ("raw_input", update.raw_input),
                ("raw_output", update.raw_output),
            ):
                if value is not None:
                    setattr(tool, name, value)
            tool.touch()
        else:
            return  # plans, usage, commands, modes: not shown yet
        self._changed()

    def _append_text(self, kind: str, text: str) -> None:
        last = self._last_text
        if last is not None and last.kind == kind and self.entries and self.entries[-1] is last:
            last.text += text
            last.touch()
            return
        entry = TextEntry(kind=kind, text=text)
        self._append(entry)
        self._last_text = entry

    async def _ask_permission(
        self, tool_call: Any, options: list[PermissionOption]
    ) -> RequestPermissionResponse:
        tool = self._tools.get(getattr(tool_call, "tool_call_id", "") or "")
        entry = PermissionEntry(
            title=getattr(tool_call, "title", None)
            or (tool.title if tool else "")
            or "The agent asks to go on",
            tool_kind=_tool_kind(getattr(tool_call, "kind", None)) or (tool.tool_kind if tool else None),
            tool_call_id=getattr(tool_call, "tool_call_id", None),
            raw_input=getattr(tool_call, "raw_input", None),
            options=[PermissionChoice(o.option_id, o.name, str(o.kind)) for o in options],
        )
        self._append(entry)
        self._last_text = None
        if self.status != RUNNING or self.cancelling:
            entry.state = CANCELLED
            self._changed()
            return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))
        future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
        self._waiting[entry.id] = future
        self._changed()
        try:
            option_id = await future
        except asyncio.CancelledError:
            if entry.is_open:
                entry.state = WITHDRAWN
                entry.touch()
                self._changed()
            raise
        finally:
            self._waiting.pop(entry.id, None)
        if option_id is None:
            return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))
        return RequestPermissionResponse(outcome=AllowedOutcome(option_id=option_id, outcome="selected"))

    def _close_permissions(self, state: str) -> None:
        for entry in self.open_permissions():
            entry.state = state
            entry.touch()
            future = self._waiting.get(entry.id)
            if future is not None and not future.done():
                future.set_result(None)

    # -- stopping --------------------------------------------------------------

    async def _run_stop(self) -> None:
        was_alive = self.alive
        self.status = STOPPED
        self.start_notes = []
        await self._shutdown()
        if was_alive:
            self._notice("Stopped.")
        self._checkpoint()

    async def _run_switch(self, conversation: Conversation, by: str | None) -> None:
        await self._run_stop()
        await self._wait_exit()
        self._use(conversation)
        self._changed()
        self.start(by=by)

    async def _run_close_conversation(self) -> None:
        await self._run_stop()
        await self._wait_exit()
        self.conversation = None
        self.entries = []
        self._tools = {}
        self._last_text = None
        self.agent_name = None
        self.cwd = None
        self._changed()

    async def _wait_exit(self) -> None:
        """Wait until the exit watcher let go of the stopped process."""
        for _ in range(100):
            if self._proc is None:
                return
            await asyncio.sleep(0.02)

    async def _shutdown(self) -> None:
        """Answer what waits, close the connection, and end the process group."""
        self._close_permissions(CANCELLED)
        self.cancelling = False
        conn, self._conn = self._conn, None
        if conn is not None:
            with contextlib.suppress(Exception):
                await conn.close()
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        if proc.stdin is not None:
            with contextlib.suppress(Exception):
                proc.stdin.close()
        for sig in (None, signal.SIGTERM, _SIGKILL):
            if sig is not None:
                _signal_group(proc.pid, sig)
            try:
                await asyncio.wait_for(proc.wait(), _KILL_GRACE_S)
                return
            except TimeoutError:
                continue
        logger.warning("chat %s: agent process %d still runs after SIGKILL to its group", self.id, proc.pid)

    async def _watch_exit(self, proc: asyncio.subprocess.Process) -> None:
        code = await proc.wait()
        _LIVE_GROUPS.discard(proc.pid)
        if self._proc is proc:
            self._proc = None
        if self.status in (READY, RUNNING):
            self.status = STOPPED
            self.start_notes = []
            await self._shutdown()
            self._notice(f"The agent exited (code {code}).", "warning", detail=self._log_tail())
            self._checkpoint()

    def _kill_if_alive(self, pid: int) -> None:
        if pid in _LIVE_GROUPS:
            _signal_group(pid, _SIGKILL)

    # -- internals -------------------------------------------------------------

    def _log_tail(self) -> str | None:
        try:
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return None
        tail = "\n".join(lines[-_LOG_TAIL_LINES:])[-_LOG_TAIL_CHARS:]
        return tail or None

    def _note(self, text: str, tone: str = "info") -> None:
        """Add a line to the last start's notes (:class:`StartNote`)."""
        self.start_notes.append(StartNote(text=text, tone=tone))
        self._changed()

    def _notice(self, text: str, tone: str = "info", *, detail: str | None = None) -> None:
        self._append(NoticeEntry(kind=NOTICE, text=text, tone=tone, detail=detail))
        self._last_text = None
        self._changed()

    def _append(self, entry: Entry) -> None:
        self.entries.append(entry)
        if self.conversation is not None:
            self.conversation.updated_at = now()

    def _use(self, conversation: Conversation) -> None:
        """Show ``conversation``: its entries become the chat's."""
        self.conversation = conversation
        self.entries = conversation.entries
        self._tools = {e.tool_call_id: e for e in conversation.entries if isinstance(e, ToolEntry)}
        self._last_text = None
        self._drop_replay = False
        self.picked_up = None

    def _new_conversation(self) -> Conversation:
        return Conversation(
            agent=self.profile.name,
            project=str(self.project_root) if self.project_root is not None else None,
        )

    def _checkpoint(self) -> None:
        if not self._disposed and self._checkpoint_cb is not None:
            self._checkpoint_cb(self.id)

    def _changed(self) -> None:
        if not self._disposed:
            self._notify_cb(self.id)

    def _spawn(self, coro: Any) -> None:
        name = f"chat {self.id}: {getattr(coro, '__qualname__', coro)}"
        task = asyncio.get_running_loop().create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("chat %s: task failed", self.id, exc_info=task.exception())


def preview(value: Any, limit: int = 600) -> str:
    """Return ``value`` as short JSON text for showing a tool's input or output."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str, indent=1)
    return text if len(text) <= limit else text[:limit] + "…"
