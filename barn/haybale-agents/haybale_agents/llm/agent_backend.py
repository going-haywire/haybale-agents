"""The ACP backend of the LLM nodes: an agent program endpoint answers a prompt.

So a Claude Code or Codex subscription (or any program Haywire has a recipe for) can
serve Ask LLM and Stream LLM. The endpoint (``llm.endpoints``, ``program = …``) names the
program and its model. Each call starts the program, opens one ACP session, sends the
prompt, collects the agent's message text and stops the program again: a node's call
knows nothing of an earlier one, as with a server.

What the call controls (plan decision 2.8) is all it uses:

- **No MCP servers.** ``session/new`` gets an empty list: not even the Farmhand bridge,
  so the agent cannot reach the studio. The recipe keeps the user's own MCP servers away
  (``chat.recipes``).
- **Its own tools locked**, always: the recipe turns the program's shell, file and web
  tools off, and it starts in its own folder. As in the chat, a program that reports
  another name than the recipe's in ``initialize`` is refused.
- **None of the user's own settings** where the recipe can keep them out (``node_meta``,
  ``node_env``): Claude Code's settings, CLAUDE.md files and memory; Claude Code's files
  for OpenCode. A graph answers the same on every machine.
- **No person to ask.** A permission request the agent sends anyway is rejected.
- **No capabilities.** The client advertises no file system or terminal.

The endpoint's model is asked for once the session is open, as the chat does;
:meth:`AgentBackend.probe` starts the agent with no prompt to list its models (the
endpoint dialog's menu, and *Try*). ACP has no system prompt, temperature or token
limit: the node's *System* goes first in the prompt as its own text block (with a
*Schema*, the request to answer in it: ``llm.structured``), and
*Temperature*, *Top P*, *Max tokens*, *Seed*, *Stop sequences* and *Reasoning effort* never
reach the agent (``llm.capabilities.AGENT_FIXED``: the node leaves them out and says so on its
card). The agent's thoughts come out as the node's *Thinking*; ACP gives no token counts. The probe also reads what the agent takes in
a prompt (``promptCapabilities``), for the endpoint's feature table.

Every call runs on a thread of its own with its own event loop; the caller's thread
waits for the text and checks ``cancel`` four times a second. A cancel sends
``session/cancel``, then stops the program.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import queue
import signal
import threading
from collections.abc import Callable
from dataclasses import dataclass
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
    ImageContentBlock,
    TextContentBlock,
)

from haybale_agents.chat.recipes import SESSION_TITLE, Recipe, recipe_for
from haybale_agents.chat.session import (
    _LIVE_GROUPS,
    _SIGKILL,
    AUTH_REQUIRED,
    CANCEL_GRACE_S,
    StartError,
    _library_version,
    _signal_group,
    _spawn_kwargs,
    ModelChoice,
    model_choice,
    own_folder_made,
    program_command,
    program_environment,
)
from haybale_agents.llm.backend import Cancelled, LlmError, TextRequest, TextResult
from haybale_agents.llm.capabilities import NOTHING, Detection, from_prompt_capabilities
from haybale_agents.llm.endpoints import LlmEndpoint
from haywire.api import library_storage_dir

logger = logging.getLogger(__name__)

CANCEL_POLL_S = 0.25
START_TIMEOUT_S = 120.0
"""How long starting the program and opening its session may take, each step."""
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


@dataclass(frozen=True)
class AgentProbe:
    """What a start of the agent found, with no prompt sent: who answered, and its models."""

    agent: str
    """The agent's name and version, as it reports them."""
    checked: bool
    """Whether Haywire checked the recipe with that version."""
    checked_text: str
    models: ModelChoice | None
    """The models the agent offers; ``None`` when it offers no choice."""
    features: Detection = NOTHING
    """What its ``initialize`` answer says it takes in a prompt."""


class AgentBackend:
    """Answers requests through one agent program endpoint, a new program run per call."""

    def __init__(
        self,
        endpoint: LlmEndpoint,
        *,
        start_timeout: float = START_TIMEOUT_S,
        idle_timeout: float | None = None,
        log_dir: Path | None = None,
    ) -> None:
        profile = endpoint.agent_profile()
        recipe = recipe_for(profile)
        if recipe is None:
            raise LlmError(f"{endpoint.name}: Haywire has no recipe for the program {endpoint.program!r}")
        self.endpoint = endpoint
        self.profile = profile
        self.recipe: Recipe = recipe
        self.start_timeout = start_timeout
        self.idle_timeout = idle_timeout if idle_timeout is not None else endpoint.timeout_s
        self._log_dir = log_dir

    @property
    def identity(self) -> tuple[str, ...]:
        endpoint = self.endpoint
        return ("agent", endpoint.program or "", endpoint.path or "", endpoint.model)

    @property
    def log_path(self) -> Path:
        """Return the file the program's stderr goes to, beside the chat agents' logs."""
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
        parts: list[str] = []
        thoughts: list[str] = []
        finish, notes, _ = self._run(
            request, cancel, lambda piece: _take(parts, on_text, piece), thoughts.append
        )
        return TextResult("".join(parts), finish, tuple(notes), thinking="".join(thoughts))

    def probe(self, cancel: threading.Event | None = None) -> AgentProbe:
        """Start the agent, open a session and stop it again, with no prompt: it costs no tokens.

        Raises:
            Cancelled: ``cancel`` was set.
            LlmError: The agent did not start, wants a sign-in, or is not the recipe's.
        """
        _, _, probe = self._run(None, cancel, None)
        assert probe is not None
        return probe

    def _run(
        self,
        request: TextRequest | None,
        cancel: threading.Event | None,
        on_text: Callable[[str], None] | None,
        on_thought: Callable[[str], None] | None = None,
    ) -> tuple[str | None, list[str], AgentProbe | None]:
        events: queue.Queue[Any] = queue.Queue()
        call = _AgentCall(self, request, events)
        thread = threading.Thread(target=call.run, name=f"llm-agent-{self.profile.name}", daemon=True)
        thread.start()
        finish: str | None = None
        notes: list[str] = []
        probe: AgentProbe | None = None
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
            if kind == "text" and not cancelled and on_text is not None:
                on_text(value)
            elif kind == "thinking" and on_thought is not None:
                on_thought(value)
            elif kind == "note":
                notes.append(value)
            elif kind == "finish":
                finish = value
            elif kind == "probe":
                probe = value
            elif kind == "error":
                failure = value
        thread.join(timeout=_KILL_GRACE_S)
        if cancelled:
            raise Cancelled(f"{self.profile.name}: cancelled")
        if failure is not None:
            raise failure
        return finish, notes, probe


def _take(parts: list[str], on_text: Callable[[str], None] | None, piece: str) -> None:
    parts.append(piece)
    if on_text is not None:
        on_text(piece)


class _NodeClient:
    """The ACP client handler of one call: message text out, every permission request refused."""

    def __init__(self, call: _AgentCall) -> None:
        self._call = call

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        self._call.updated()
        kind = {"agent_message_chunk": "text", "agent_thought_chunk": "thinking"}.get(
            getattr(update, "session_update", None) or ""
        )
        if kind is None:
            return  # tool calls, plans: a node gives out only the answer and its thoughts
        content = update.content
        if getattr(content, "type", None) == "text":
            self._call.put(kind, str(content.text))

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

    def __init__(self, backend: AgentBackend, request: TextRequest | None, events: queue.Queue[Any]) -> None:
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
                env.update(self.backend.recipe.node_env)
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
            recipe = self.backend.recipe
            conn = connect_to_agent(
                cast(Client, _NodeClient(self)),
                proc.stdin,
                proc.stdout,
                use_unstable_protocol=recipe.names_session,  # session/set_title is not stable ACP yet
            )
            session_id = await self._open(conn, recipe, cwd, proc)
            if session_id is None or self.request is None:
                return
            await self._prompt(conn, session_id, proc, self.request)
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
        if not recipe.sandboxes(info.name if info is not None else None):
            started = (info.title or info.name) if info is not None else "an agent that gives no name"
            raise self._error(
                f"its command started {started}, not {recipe.label}: Haywire's {recipe.label} recipe would "
                f"turn nothing off, so it cannot answer a node. Point its path at {recipe.label}'s "
                f"{recipe.command[0]}"
            )
        if info is not None and not recipe.checked_with(info.name, info.version):
            logger.warning(
                "%s: Haywire's %s recipe is not checked with %s (%s)",
                self.profile.name,
                recipe.label,
                info.version or "this version",
                recipe.checked_text,
            )
        try:
            session = await self._step(
                conn.new_session(cwd=str(cwd), mcp_servers=[], **_node_meta(recipe)), proc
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
        if self.request is None:
            agent = " ".join(p for p in ((info.title or info.name), info.version) if p) if info else ""
            self.put(
                "probe",
                AgentProbe(
                    agent=agent or recipe.label,
                    checked=recipe.checked_with(info.name if info else None, info.version if info else None),
                    checked_text=recipe.checked_text,
                    models=model_choice(getattr(session, "config_options", None)),
                    features=from_prompt_capabilities(
                        getattr(init.agent_capabilities, "prompt_capabilities", None)
                    ),
                ),
            )
            return session_id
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

    async def _prompt(
        self, conn: Any, session_id: str, proc: asyncio.subprocess.Process, request: TextRequest
    ) -> None:
        assert self._stop is not None and self._loop is not None
        blocks: list[Any] = []
        if request.system.strip():
            blocks.append(TextContentBlock(type="text", text=request.system))
        blocks.append(TextContentBlock(type="text", text=request.prompt))
        if request.image is not None:
            blocks.append(
                ImageContentBlock(type="image", data=request.image.data, mime_type=request.image.mime_type)
            )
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


def _node_meta(recipe: Recipe) -> dict[str, Any]:
    """Return the ``_meta`` of ``session/new`` for a node: the recipe's node options, else its own."""
    return dict(recipe.node_meta if recipe.node_meta is not None else recipe.meta)
