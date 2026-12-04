"""The ACP backend of the LLM nodes: a sandboxed agent profile answers a prompt.

So a Claude Code or Codex subscription (or any program Haywire has a recipe for) can
serve Ask LLM and Stream LLM. Each call starts the profile's program, opens one ACP
session, sends the prompt, collects the agent's message text and stops the program
again: a node's call knows nothing of an earlier one, as with an LLM endpoint.

What the call controls (plan decision 2.8) is all it uses:

- **No MCP servers.** ``session/new`` gets an empty list: not even the Farmhand bridge,
  so the agent cannot reach the studio. The recipe keeps the user's own MCP servers away
  (``chat.recipes``).
- **Its own tools locked.** Only a *sandboxed* profile serves a node: its recipe turns
  the program's shell, file and web tools off. An Open profile, or another program, is an
  error on the node, never a fallback. As in the chat, a program that reports another
  name than the recipe's in ``initialize`` is refused.
- **No person to ask.** A permission request the agent sends anyway is rejected.
- **No capabilities.** The client advertises no file system or terminal, and answers
  none of those methods.

The profile's model (``model``) is asked for once the session is open, as the chat does.
ACP has no system prompt, temperature or token limit: the node's *System* goes first in
the prompt as its own text block, and *Temperature* and *Max tokens* do not reach the
agent (the node says so on its card).

Every call runs on a thread of its own with its own event loop; the caller's thread
waits for the text and checks ``cancel`` four times a second. A cancel sends
``session/cancel``, then stops the program.
"""

from __future__ import annotations

import asyncio
import contextlib
import queue
import signal
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from acp import PROTOCOL_VERSION, RequestError, connect_to_agent
from acp.interfaces import Client
from acp.schema import (
    AllowedOutcome,
    ClientCapabilities,
    DeniedOutcome,
    FileSystemCapabilities,
    Implementation,
    PermissionOption,
    RequestPermissionResponse,
    TextContentBlock,
)

from haybale_agents.chat.profiles import AgentProfile
from haybale_agents.chat.recipes import SESSION_TITLE, recipe_for
from haybale_agents.chat.session import (
    _LIVE_GROUPS,
    _SIGKILL,
    AUTH_REQUIRED,
    CANCEL_GRACE_S,
    StartError,
    _library_version,
    _signal_group,
    _spawn_kwargs,
    model_choice,
    own_folder_made,
    program_command,
    program_environment,
    session_meta,
)
from haybale_agents.llm.backend import Cancelled, LlmError, TextRequest, TextResult
from haywire.api import library_storage_dir

CANCEL_POLL_S = 0.25
START_TIMEOUT_S = 120.0
"""How long starting the program and opening its session may take, each step."""
IDLE_TIMEOUT_S = 600.0
"""How long a turn may go without any update from the agent before the call fails."""
_KILL_GRACE_S = 2.0
_LOG_TAIL_LINES = 5

_REJECT_KINDS = ("reject_once", "reject_always")
_FINISH = {"end_turn": "stop", "max_tokens": "length"}
"""ACP stop reasons that end a call with an answer, as the endpoint's ``finish_reason``."""
_FAILED_STOPS = {
    "refusal": "the agent refused to answer",
    "max_turn_requests": "the agent reached its limit of requests for one turn",
    "cancelled": "the agent ended the turn without an answer",
}

_DONE = object()


def serves_nodes(profile: AgentProfile) -> bool:
    """Return whether ``profile`` may answer a node: it is sandboxed by a recipe Haywire has."""
    return recipe_for(profile) is not None


class AgentBackend:
    """Answers requests through one sandboxed agent profile, a new program run per call."""

    def __init__(
        self,
        profile: AgentProfile,
        *,
        start_timeout: float = START_TIMEOUT_S,
        idle_timeout: float = IDLE_TIMEOUT_S,
        log_dir: Path | None = None,
    ) -> None:
        if not serves_nodes(profile):
            raise LlmError(not_served(profile))
        self.profile = profile
        self.start_timeout = start_timeout
        self.idle_timeout = idle_timeout
        self._log_dir = log_dir

    @property
    def identity(self) -> tuple[str, ...]:
        profile = self.profile
        return ("agent", profile.program or "", profile.path or "", profile.model or "")

    @property
    def log_path(self) -> Path:
        """Return the file the program's stderr goes to, beside the chat's."""
        folder = self._log_dir if self._log_dir is not None else library_storage_dir(__name__) / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{self.profile.name}.node.log"

    def complete(
        self,
        request: TextRequest,
        *,
        cancel: threading.Event | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> TextResult:
        events: queue.Queue[Any] = queue.Queue()
        call = _AgentCall(self, request, events)
        thread = threading.Thread(target=call.run, name=f"llm-agent-{self.profile.name}", daemon=True)
        thread.start()
        parts: list[str] = []
        finish: str | None = None
        notes: list[str] = []
        failure: BaseException | None = None
        cancelled = False
        while True:
            if cancel is not None and cancel.is_set():
                cancelled = True
                call.stop()  # again at each poll: idempotent, and safe while the call starts
            try:
                kind, value = events.get(timeout=CANCEL_POLL_S)
            except queue.Empty:
                continue
            if kind is _DONE:
                break
            if kind == "text" and not cancelled:
                parts.append(value)
                if on_text is not None:
                    on_text(value)
            elif kind == "note":
                notes.append(value)
            elif kind == "finish":
                finish = value
            elif kind == "error":
                failure = value
        thread.join(timeout=_KILL_GRACE_S)
        if cancelled:
            raise Cancelled(f"{self.profile.name}: cancelled")
        if failure is not None:
            raise failure
        if request.temperature is not None or request.max_tokens is not None:
            notes.append("Temperature and Max tokens do not reach an agent; it answers with its own")
        return TextResult("".join(parts), finish, tuple(notes))


def not_served(profile: AgentProfile) -> str:
    """Return why ``profile`` cannot answer a node, in words a node error shows."""
    return (
        f"the agent {profile.name!r} is Open: it keeps its own tools (shell, files, web), so it "
        "cannot answer a node. Only a sandboxed agent can; make it Sandboxed in the Agents editor"
    )


class _NodeClient:
    """The ACP client handler of one call: message text out, every permission request refused."""

    def __init__(self, call: _AgentCall) -> None:
        self._call = call

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        self._call.updated()
        if getattr(update, "session_update", None) != "agent_message_chunk":
            return  # thoughts, tool calls, plans: a node gives out only the answer
        content = update.content
        if getattr(content, "type", None) == "text":
            self._call.put("text", str(content.text))

    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[PermissionOption], **kwargs: Any
    ) -> RequestPermissionResponse:
        self._call.updated()
        title = getattr(tool_call, "title", None) or "to go on"
        self._call.note(f"The agent asked {title!r}; refused, since a node has nobody to ask")
        reject = next((o for o in options if str(o.kind) in _REJECT_KINDS), None)
        if reject is None:
            return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))
        return RequestPermissionResponse(
            outcome=AllowedOutcome(option_id=reject.option_id, outcome="selected")
        )


class _AgentCall:
    """One call: the program's run, on the thread that calls :meth:`run`."""

    def __init__(self, backend: AgentBackend, request: TextRequest, events: queue.Queue[Any]) -> None:
        self.backend = backend
        self.profile = backend.profile
        self.request = request
        self.events = events
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._stop_early = False
        self._last_update = 0.0
        self._notes: set[str] = set()

    # -- from the caller's thread -------------------------------------------------

    def stop(self) -> None:
        """Ask the call to end: ``session/cancel``, then the program stops."""
        loop, stop = self._loop, self._stop
        if loop is None or stop is None:
            self._stop_early = True
            return
        with contextlib.suppress(RuntimeError):  # the loop has closed: the call is over
            loop.call_soon_threadsafe(stop.set)

    # -- on the call's thread ------------------------------------------------------

    def run(self) -> None:
        try:
            asyncio.run(self._main())
        except BaseException as exc:  # noqa: BLE001 — boundary: the caller must hear of every failure
            self.put("error", exc if isinstance(exc, LlmError) else LlmError(f"{self.profile.name}: {exc}"))
        finally:
            self.events.put((_DONE, None))

    def put(self, kind: str, value: Any) -> None:
        self.events.put((kind, value))

    def note(self, text: str) -> None:
        if text not in self._notes:
            self._notes.add(text)
            self.put("note", text)

    def updated(self) -> None:
        loop = self._loop
        if loop is not None:
            self._last_update = loop.time()

    def _error(self, message: str) -> LlmError:
        return LlmError(f"{self.profile.name}: {message}")

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        if self._stop_early:
            return
        proc: asyncio.subprocess.Process | None = None
        conn: Any = None
        try:
            try:
                command = program_command(self.profile)
                cwd = own_folder_made(self.profile)
                env, missing = program_environment(self.profile)
            except StartError as exc:
                raise self._error(str(exc)) from None
            if missing:
                self.note(f"Not set in the studio's environment, so not passed: {', '.join(missing)}")
            with self.backend.log_path.open("ab") as log:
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
            _LIVE_GROUPS.add(proc.pid)
            assert proc.stdin is not None and proc.stdout is not None
            recipe = recipe_for(self.profile)
            assert recipe is not None  # AgentBackend takes only a sandboxed profile
            conn = connect_to_agent(
                cast(Client, _NodeClient(self)),
                proc.stdin,
                proc.stdout,
                use_unstable_protocol=recipe.names_session,  # session/set_title is not stable ACP yet
            )
            session_id = await self._open(conn, recipe, cwd, proc)
            if session_id is None:
                return
            await self._prompt(conn, session_id, proc)
        except (ConnectionError, OSError) as exc:
            if proc is not None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(proc.wait(), _KILL_GRACE_S)
            raise self._exited(proc, f"the agent stopped answering ({exc})") from None
        finally:
            await self._shutdown(conn, proc)

    async def _step(self, awaitable: Any, proc: asyncio.subprocess.Process) -> Any:
        """Await one start step within the start timeout; ``None`` when the call is stopped."""
        assert self._stop is not None
        step = asyncio.ensure_future(awaitable)
        stopped = asyncio.ensure_future(self._stop.wait())
        try:
            done, _ = await asyncio.wait(
                {step, stopped}, timeout=self.backend.start_timeout, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            stopped.cancel()
        if step in done:
            return step.result()
        step.cancel()
        if stopped in done:
            return None
        raise self._exited(
            proc, f"the agent did not answer within {self.backend.start_timeout:.0f} s while starting"
        )

    async def _open(self, conn: Any, recipe: Any, cwd: Path, proc: asyncio.subprocess.Process) -> str | None:
        """Initialize and open a session with no MCP servers; return its id, ``None`` when stopped."""
        init = await self._step(
            conn.initialize(
                protocol_version=PROTOCOL_VERSION,
                client_capabilities=ClientCapabilities(
                    fs=FileSystemCapabilities(read_text_file=False, write_text_file=False), terminal=False
                ),
                client_info=Implementation(
                    name="haybale-agents", title="Haywire", version=_library_version()
                ),
            ),
            proc,
        )
        if init is None:
            return None
        if init.protocol_version != PROTOCOL_VERSION:
            raise self._error(
                f"the agent speaks ACP version {init.protocol_version}; this studio speaks {PROTOCOL_VERSION}"
            )
        info = init.agent_info
        if not recipe.locks(info.name if info is not None else None):
            started = (info.title or info.name) if info is not None else "an agent that gives no name"
            raise self._error(
                f"its command started {started}, not {recipe.label}: Haywire's {recipe.label} recipe would "
                f"turn nothing off, so it cannot answer a node. Point its path at {recipe.label}'s "
                f"{recipe.command[0]}"
            )
        if info is not None and not recipe.checked_with(info.name, info.version):
            self.note(
                f"Haywire's {recipe.label} recipe is not checked with {info.version or 'this version'} "
                f"({recipe.checked_text})"
            )
        try:
            session = await self._step(
                conn.new_session(cwd=str(cwd), mcp_servers=[], **session_meta(self.profile)), proc
            )
        except RequestError as exc:
            if exc.code == AUTH_REQUIRED:
                methods = ", ".join(m.name for m in init.auth_methods or []) or "its own login"
                raise self._error(
                    f"{self.profile.label} wants you to sign in first ({methods}); sign in with it in a terminal"
                ) from None
            raise self._error(f"the agent refused to open a session: {exc}") from None
        if session is None:
            return None
        session_id = str(session.session_id)
        if recipe.names_session:
            try:
                titled = await self._step(
                    conn.set_session_title(session_id=session_id, title=SESSION_TITLE), proc
                )
            except RequestError:
                titled = None
                if not self._stopped:
                    raise self._error(
                        f"{self.profile.label} did not take a title for the session, so it would name it "
                        "itself in a side thread with your own settings for it, shell included; update it"
                    ) from None
            if titled is None:
                return None
        if not await self._choose_model(conn, session_id, session, proc):
            return None
        return session_id

    @property
    def _stopped(self) -> bool:
        return self._stop is not None and self._stop.is_set()

    async def _choose_model(
        self, conn: Any, session_id: str, session: Any, proc: asyncio.subprocess.Process
    ) -> bool:
        """Ask the agent for the profile's model; return ``False`` when the call is stopped."""
        wanted = self.profile.model
        model = model_choice(getattr(session, "config_options", None))
        if wanted is None or model is None or wanted == model.current:
            return True
        if not model.offers(wanted):
            self.note(
                f"{self.profile.label} no longer offers the model {wanted}; it used {model.label(model.current)}"
            )
            return True
        try:
            done = await self._step(
                conn.set_config_option(config_id=model.config_id, session_id=session_id, value=wanted), proc
            )
        except RequestError as exc:
            self.note(f"{self.profile.label} did not switch to the model {wanted}: {exc}")
            return True
        return done is not None

    async def _prompt(self, conn: Any, session_id: str, proc: asyncio.subprocess.Process) -> None:
        assert self._stop is not None and self._loop is not None
        blocks = []
        if self.request.system.strip():
            blocks.append(TextContentBlock(type="text", text=self.request.system))
        blocks.append(TextContentBlock(type="text", text=self.request.prompt))
        self._last_update = self._loop.time()
        turn = asyncio.ensure_future(conn.prompt(session_id=session_id, prompt=blocks))
        stopped = asyncio.ensure_future(self._stop.wait())
        try:
            while True:
                left = self._last_update + self.backend.idle_timeout - self._loop.time()
                if left <= 0:
                    await self._cancel_turn(conn, session_id, turn)
                    raise self._error(
                        f"the agent sent nothing for {self.backend.idle_timeout:.0f} s; the call gave up"
                    )
                done, _ = await asyncio.wait(
                    {turn, stopped}, timeout=left, return_when=asyncio.FIRST_COMPLETED
                )
                if turn in done:
                    break
                if stopped in done:
                    await self._cancel_turn(conn, session_id, turn)
                    return
        finally:
            stopped.cancel()
        try:
            response = turn.result()
        except RequestError as exc:
            raise self._error(f"the agent answered with an error: {exc}") from None
        reason = str(response.stop_reason)
        if reason in _FINISH:
            self.put("finish", _FINISH[reason])
            return
        raise self._error(_FAILED_STOPS.get(reason, f"the agent stopped ({reason})"))

    async def _cancel_turn(self, conn: Any, session_id: str, turn: asyncio.Future[Any]) -> None:
        """Send ``session/cancel`` and give the turn a moment to end; the program stops afterwards."""
        with contextlib.suppress(Exception):
            await asyncio.wait_for(conn.cancel(session_id=session_id), CANCEL_GRACE_S)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.shield(turn), CANCEL_GRACE_S)
        turn.cancel()

    def _exited(self, proc: asyncio.subprocess.Process | None, message: str) -> LlmError:
        """Return the error for a program that stopped answering, with the last lines of its log."""
        code = proc.returncode if proc is not None else None
        if code is not None:
            message = f"the agent exited (code {code})"
        tail = self._log_tail()
        return self._error(f"{message}{': ' + tail if tail else ''}")

    def _log_tail(self) -> str:
        try:
            lines = self.backend.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        return " / ".join(line.strip() for line in lines[-_LOG_TAIL_LINES:] if line.strip())[-600:]

    async def _shutdown(self, conn: Any, proc: asyncio.subprocess.Process | None) -> None:
        """Close the connection and end the program's process group."""
        if conn is not None:
            with contextlib.suppress(Exception):
                await conn.close()
        if proc is None:
            return
        try:
            if proc.returncode is not None:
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
        finally:
            _LIVE_GROUPS.discard(proc.pid)
