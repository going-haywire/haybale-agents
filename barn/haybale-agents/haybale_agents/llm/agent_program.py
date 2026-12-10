"""An agent program kept open for Ask LLM and Stream LLM: one per endpoint, a fresh session per call.

Starting an agent program costs time at every call (``llm.agent_backend``). So the nodes
share one running program per endpoint (:data:`PROGRAMS`) and each call opens a fresh,
empty session in it, sends its prompt and closes the session again with
``session/close``: a call still knows nothing of an earlier one, and the sandbox is the
same as for a one-shot call. Sessions of several nodes run side by side in the program.

A program that does not offer ``session/close`` is not kept open: its sessions would pile
up (Claude Code runs one process per session). Its nodes call it once per call, as before.

The program runs while a node holds it: a node holds the program of its endpoint from its
first call until its graph stops or the node is removed, and the last node to let go stops
it. Nothing stops it on a timer. The studio's exit ends it with every program
(``chat.session``). Each node that uses an endpoint hears its program's state
(:data:`~haybale_agents.llm.agent_backend.PROGRAM_STATES`) for its *Program*.

A cancelled call cancels and closes its own session; the program goes on for the others.
A program that exits fails every call it was answering; the next call starts it again.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import contextlib
import queue
import threading
from collections.abc import Callable, Hashable
from pathlib import Path
from typing import Any

from haybale_agents.chat.session import CANCEL_GRACE_S
from haybale_agents.llm.agent_backend import (
    _KILL_GRACE_S,
    _TURN_DONE,
    CANCEL_POLL_S,
    PROGRAM_RUNNING,
    PROGRAM_STARTING,
    PROGRAM_STOPPED,
    AgentBackend,
    _AgentCall,
    _collect,
    _NodeClient,
)
from haybale_agents.llm.backend import Cancelled, LlmError, TextRequest, TextResult
from haybale_agents.llm.endpoints import LlmEndpoint

ProgramKey = tuple[Any, ...]
Listener = Callable[[str], None]


def program_key(endpoint: LlmEndpoint) -> ProgramKey:
    """Return what decides an endpoint's program: another value starts another program."""
    return (
        endpoint.name,
        endpoint.program,
        endpoint.path,
        endpoint.env,
        endpoint.model,
        endpoint.timeout_s,
    )


class _Unshared(Exception):
    """The program does not close sessions, so it is not kept open."""


class _Router:
    """The ACP client handler of a shared program: each session's updates go to its own call."""

    def __init__(self, program: AgentProgram) -> None:
        self._program = program

    def _client(self, session_id: str) -> _NodeClient | None:
        call = self._program._calls.get(session_id)
        return _NodeClient(call) if call is not None else None

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        client = self._client(session_id)
        if client is not None:
            await client.session_update(session_id, update, **kwargs)

    async def request_permission(
        self, session_id: str, tool_call: Any, options: list[Any], **kwargs: Any
    ) -> Any:
        client = self._client(session_id)
        if client is None:  # a session no call answers for: refused all the same
            client = _NodeClient(_AgentCall(self._program.backend, None, queue.Queue()))
        return await client.request_permission(session_id, tool_call, options, **kwargs)


class AgentProgram:
    """One agent program, kept running; each :meth:`complete` is a fresh session in it.

    ``on_state`` hears each change of the program's state, from the caller's thread or
    the program's own.
    """

    def __init__(self, backend: AgentBackend, on_state: Listener | None = None) -> None:
        self.backend = backend
        self._on_state = on_state
        self._host = _AgentCall(backend, None, queue.Queue(), persistent=True)
        """The program's own start and stop steps; its notes are each call's."""
        self._ready: concurrent.futures.Future[bool] = concurrent.futures.Future()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._calls: dict[str, _AgentCall] = {}
        """The calls answering now, by their session's id."""
        self._active: set[_AgentCall] = set()
        """The calls given to the program and not yet answered."""
        self._conn: Any = None
        self._proc: asyncio.subprocess.Process | None = None
        self._cwd: Path | None = None
        self._init: Any = None
        self._closed = False
        self._gone = False
        """The program stopped answering: it ends, and a failed call waits for that."""
        self._notes: list[str] = []

    @property
    def closed(self) -> bool:
        """Return whether the program has stopped (or failed to start): it takes no more calls."""
        return self._closed

    @property
    def is_running(self) -> bool:
        return self._ready.done() and not self._closed

    # -- from the caller's thread -------------------------------------------------

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(
                target=self._run, name=f"llm-program-{self.backend.profile.name}", daemon=True
            )
            self._tell(PROGRAM_STARTING)
            self._thread.start()

    def complete(
        self,
        request: TextRequest,
        *,
        cancel: threading.Event | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> TextResult:
        """Answer ``request`` in a fresh session of the program, started if it is not yet.

        Raises:
            _Unshared: The program does not close sessions; nothing was sent.
            Cancelled: ``cancel`` was set.
            LlmError: The program did not start, or the call failed.
        """
        self.start()
        self._wait_ready(cancel)
        events: queue.Queue[Any] = queue.Queue()
        call = _AgentCall(self.backend, request, events)
        for note in self._notes:
            call.note(note)
        with self._lock:
            loop = self._host._loop
            if self._closed or loop is None:
                raise LlmError(f"{self.backend.profile.name}: the agent program stopped")
            self._active.add(call)
            try:
                asyncio.run_coroutine_threadsafe(self._session_call(call), loop)
            except RuntimeError:  # the loop closed just now: _run's end answers the call
                pass
        heard = _collect(call, events, cancel, on_text, None, keep_thoughts=True)
        if heard.failure is not None and self._gone:
            self._join()  # so the next call starts a new program, and Program says stopped first
        heard.raise_failure(self.backend.profile.name)
        return TextResult(
            "".join(heard.parts), heard.finish, tuple(heard.notes), thinking="".join(heard.thoughts)
        )

    def close(self) -> None:
        """Stop the program; a call it is answering fails."""
        with self._lock:
            thread = self._thread
            if thread is None:
                self._closed = True
                return
        self._host.stop()
        self._join()

    def _join(self) -> None:
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=_KILL_GRACE_S * 3 + CANCEL_GRACE_S * 2 + 1)

    def _wait_ready(self, cancel: threading.Event | None) -> None:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled(f"{self.backend.profile.name}: cancelled")
            try:
                shared = self._ready.result(timeout=CANCEL_POLL_S)
            except concurrent.futures.TimeoutError:
                continue
            if not shared:
                raise _Unshared()
            if self._closed:
                raise LlmError(f"{self.backend.profile.name}: the agent program stopped")
            return

    def _tell(self, state: str) -> None:
        if self._on_state is not None:
            self._on_state(state)

    # -- on the program's thread ---------------------------------------------------

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except BaseException as exc:  # noqa: BLE001 — boundary: the waiting callers must hear of it
            failure = exc if isinstance(exc, LlmError) else LlmError(f"{self.backend.profile.name}: {exc}")
            if not self._ready.done():
                self._ready.set_exception(failure)
        finally:
            stopped = LlmError(f"{self.backend.profile.name}: the agent program stopped")
            with self._lock:
                self._closed = True
                left, self._active = list(self._active), set()
            for call in left:  # given just as the program closed: never sent
                call.put("error", stopped)
                call.events.put((_TURN_DONE, None))
            if not self._ready.done():
                self._ready.set_exception(stopped)
            self._tell(PROGRAM_STOPPED)

    async def _main(self) -> None:
        host = self._host
        host._stop = asyncio.Event()
        host._loop = asyncio.get_running_loop()
        if host._stop_early:
            return
        proc: asyncio.subprocess.Process | None = None
        conn: Any = None
        try:
            try:
                proc, conn, cwd = await host._spawn(_Router(self))
                self._notes = self._host_notes()
                init = await host._initialize(conn, proc)
            except (ConnectionError, OSError) as exc:
                raise host._exited(proc, f"the agent stopped answering ({exc})") from None
            if init is None:
                return
            capabilities = getattr(init.agent_capabilities, "session_capabilities", None)
            if getattr(capabilities, "close", None) is None:
                self._ready.set_result(False)
                return
            self._conn, self._proc, self._cwd, self._init = conn, proc, cwd, init
            self._tell(PROGRAM_RUNNING)
            self._ready.set_result(True)
            exited = asyncio.ensure_future(proc.wait())
            stopped = asyncio.ensure_future(host._stop.wait())
            try:
                await asyncio.wait({exited, stopped}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                stopped.cancel()
            self._gone = True
            reason = (
                host._exited(proc, "the agent program stopped")
                if exited.done()
                else LlmError(f"{self.backend.profile.name}: the agent program was stopped")
            )
            exited.cancel()
            await self._end_calls(reason)
        finally:
            self._closed = True
            await host._shutdown(conn, proc)

    def _host_notes(self) -> list[str]:
        notes: list[str] = []
        while True:
            try:
                kind, value = self._host.events.get_nowait()
            except queue.Empty:
                return notes
            if kind == "note":
                notes.append(value)

    async def _end_calls(self, reason: LlmError) -> None:
        """Fail every call still answering with ``reason`` and wait for them to end."""
        with self._lock:
            self._closed = True
            calls = list(self._active)
        for call in calls:
            call.put("error", reason)
            call.stop()
        deadline = asyncio.get_running_loop().time() + CANCEL_GRACE_S * 2 + 1
        while self._active and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.05)

    async def _session_call(self, call: _AgentCall) -> None:
        """Answer one call in a session of its own, closed again afterwards."""
        call._stop = asyncio.Event()
        call._loop = asyncio.get_running_loop()
        conn, proc, cwd = self._conn, self._proc, self._cwd
        assert proc is not None and cwd is not None
        session_id: str | None = None
        try:
            if self._host._stopped:
                call.put("error", LlmError(f"{self.backend.profile.name}: the agent program stopped"))
                return
            if call._stop_early:
                return
            session_id = await call._new_session(conn, cwd, proc, self._init)
            if session_id is None:
                return
            self._calls[session_id] = call
            await call._prompt(conn, session_id, proc, call.request)  # type: ignore[arg-type]
        except (ConnectionError, OSError) as exc:
            self._gone = True
            call.put("error", self._host._exited(proc, f"the agent stopped answering ({exc})"))
        except BaseException as exc:  # noqa: BLE001 — boundary: the caller must hear of every failure
            call.put("error", exc if isinstance(exc, LlmError) else call._error(str(exc)))
        finally:
            if session_id is not None:
                self._calls.pop(session_id, None)
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(conn.close_session(session_id=session_id), CANCEL_GRACE_S)
            with self._lock:
                self._active.discard(call)
            call.events.put((_TURN_DONE, None))


class SharedPrograms:
    """The kept-open agent programs, one per endpoint, and the nodes that hold and hear them.

    A holder (a node) holds the program it last called from :meth:`answerer` until
    :meth:`release`; it hears that program's state until ``release(..., forget=True)``.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._programs: dict[ProgramKey, AgentProgram] = {}
        self._holders: dict[ProgramKey, set[Hashable]] = {}
        self._watching: dict[Hashable, tuple[ProgramKey, Listener]] = {}
        self._states: dict[ProgramKey, str] = {}
        self._unshared: set[ProgramKey] = set()

    def answerer(self, holder: Hashable, backend: AgentBackend, on_state: Listener) -> SharedAnswerer:
        """Return what answers ``holder``'s calls through ``backend``'s endpoint; it holds its program."""
        key = program_key(backend.endpoint)
        with self._lock:
            watched = self._watching.get(holder)
            if watched is not None and watched[0] != key:
                self.release(holder, forget=True)
            self._watching[holder] = (key, on_state)
            self._holders.setdefault(key, set()).add(holder)
            state = self._states.get(key, PROGRAM_STOPPED)
        on_state(state)
        return SharedAnswerer(self, key, backend)

    def release(self, holder: Hashable, *, forget: bool = False) -> None:
        """``holder`` lets go of its program (its graph stopped); the last one stops it.

        ``forget``: it no longer hears the program's state either (the node is removed).
        """
        closing: AgentProgram | None = None
        with self._lock:
            watched = self._watching.get(holder)
            if watched is None:
                return
            key = watched[0]
            if forget:
                del self._watching[holder]
            holders = self._holders.get(key, set())
            holders.discard(holder)
            if not holders:
                self._holders.pop(key, None)
                closing = self._programs.pop(key, None)
        if closing is not None:
            closing.close()

    def close_all(self) -> None:
        """Stop every program and forget every holder (the tests)."""
        with self._lock:
            programs = list(self._programs.values())
            self._programs.clear()
            self._holders.clear()
            self._watching.clear()
            self._states.clear()
            self._unshared.clear()
        for program in programs:
            program.close()

    def is_shared(self, key: ProgramKey) -> bool:
        return key not in self._unshared

    def _program(self, key: ProgramKey, backend: AgentBackend) -> AgentProgram:
        with self._lock:
            program = self._programs.get(key)
            if program is None or program.closed:
                program = AgentProgram(backend)
                program._on_state = functools.partial(self._tell, key, program)
                self._programs[key] = program
            return program

    def _tell(self, key: ProgramKey, program: AgentProgram | None, state: str) -> None:
        with self._lock:
            if state == PROGRAM_STOPPED and self._programs.get(key) not in (None, program):
                return  # an earlier program of the key: its successor speaks for it
            self._states[key] = state
            listeners = [listener for watched, listener in self._watching.values() if watched == key]
        for listener in listeners:
            listener(state)

    def _unshare(self, key: ProgramKey) -> None:
        with self._lock:
            self._unshared.add(key)
            self._programs.pop(key, None)  # it stops by itself, and says so


class SharedAnswerer:
    """A :class:`~haybale_agents.llm.backend.TextBackend` answering through an endpoint's shared program."""

    def __init__(self, programs: SharedPrograms, key: ProgramKey, backend: AgentBackend) -> None:
        self._programs = programs
        self._key = key
        self.backend = backend

    @property
    def endpoint(self) -> LlmEndpoint:
        return self.backend.endpoint

    @property
    def identity(self) -> tuple[str, ...]:
        return self.backend.identity

    def complete(
        self,
        request: TextRequest,
        *,
        cancel: threading.Event | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> TextResult:
        if not self._programs.is_shared(self._key):
            return self.backend.complete(request, cancel=cancel, on_text=on_text)
        program = self._programs._program(self._key, self.backend)
        try:
            return program.complete(request, cancel=cancel, on_text=on_text)
        except _Unshared:
            self._programs._unshare(self._key)
            return self.backend.complete(request, cancel=cancel, on_text=on_text)


PROGRAMS = SharedPrograms()
"""The studio's kept-open agent programs."""
