"""The kept-open agent program of Ask LLM and Stream LLM, against the scripted agent: no network, no model."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from chat_support import scripted_profile  # noqa: F401  (loads the scripted recipe)

from haybale_agents.llm.agent_backend import AgentBackend
from haybale_agents.llm.agent_program import PROGRAMS, SharedAnswerer, program_key
from haybale_agents.llm.backend import Cancelled, LlmError, TextRequest
from haybale_agents.llm.endpoints import LlmEndpoint


def _backend(**changes: Any) -> AgentBackend:
    fields: dict[str, Any] = {"name": "scripted", "label": "Scripted", "program": "scripted"}
    fields.update(changes)
    return AgentBackend(LlmEndpoint(**fields), start_timeout=20)


class _Holder:
    """A node's part: it holds a program and hears its states."""

    def __init__(self, backend: AgentBackend) -> None:
        self.states: list[str] = []
        self.answerer: SharedAnswerer = PROGRAMS.answerer(self, backend, self.states.append)

    def ask(self, prompt: str, **request: Any) -> str:
        return self.answerer.complete(TextRequest(prompt=prompt, **request)).text


def _pid(holder: _Holder) -> tuple[int, int]:
    pid, sessions = holder.ask("/pid").split()
    return int(pid), int(sessions)


def test_calls_share_one_program_each_in_a_fresh_session(chat_home: Path) -> None:
    holder = _Holder(_backend())

    assert holder.ask("first", system="SYS ") == "SYS first"
    assert holder.ask("/recall") == "recall: "  # a new session: it knows no earlier call
    first, open_sessions = _pid(holder)
    assert open_sessions == 1  # each earlier call's session was closed
    assert _pid(holder)[0] == first
    assert holder.states == ["stopped", "starting", "running"]


def test_two_nodes_on_one_endpoint_share_its_program(chat_home: Path) -> None:
    one, two = _Holder(_backend()), _Holder(_backend())
    assert _pid(one)[0] == _pid(two)[0]
    assert two.states[-1] == "running"

    other = _Holder(_backend(model="big"))  # another model: another program
    assert _pid(other)[0] != _pid(one)[0]


def test_calls_at_once_get_each_their_own_answer(chat_home: Path) -> None:
    holder = _Holder(_backend())
    holder.ask("warm up")
    answers: dict[int, str] = {}

    def ask(index: int) -> None:
        answers[index] = holder.ask(f"/answer number {index}")

    threads = [threading.Thread(target=ask, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert answers == {i: f"number {i}" for i in range(4)}


def test_a_cancelled_call_leaves_the_program_running(chat_home: Path) -> None:
    holder = _Holder(_backend())
    before = _pid(holder)[0]
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()

    with pytest.raises(Cancelled):
        holder.answerer.complete(TextRequest("/slow"), cancel=cancel)

    assert _pid(holder) == (before, 1)
    assert holder.states[-1] == "running"


def test_a_failed_call_leaves_the_program_running(chat_home: Path) -> None:
    holder = _Holder(_backend())
    before = _pid(holder)[0]
    with pytest.raises(LlmError, match="ended the turn without an answer"):
        holder.ask("/give-up")
    assert _pid(holder)[0] == before


def test_a_program_that_exits_fails_the_call_and_starts_again(chat_home: Path) -> None:
    holder = _Holder(_backend())
    before = _pid(holder)[0]

    with pytest.raises(LlmError, match=r"exited \(code 3\)"):
        holder.ask("/exit")
    assert holder.states[-1] == "stopped"

    assert _pid(holder)[0] != before
    assert holder.states[-2:] == ["starting", "running"]


def test_the_last_holder_to_let_go_stops_the_program(chat_home: Path) -> None:
    one, two = _Holder(_backend()), _Holder(_backend())
    one.ask("hi")
    program = PROGRAMS._programs[program_key(one.answerer.endpoint)]

    PROGRAMS.release(one)
    assert program.is_running and two.states[-1] == "running"

    PROGRAMS.release(two)
    assert program.closed
    assert one.states[-1] == two.states[-1] == "stopped"  # both still hear it

    one.ask("again")  # a holder that calls again holds it again
    assert one.states[-1] == "running"


def test_a_forgotten_holder_hears_nothing_more(chat_home: Path) -> None:
    holder = _Holder(_backend())
    holder.ask("hi")
    PROGRAMS.release(holder, forget=True)
    heard = list(holder.states)

    _Holder(_backend()).ask("someone else")
    assert holder.states == heard


def test_a_program_without_session_close_is_called_once_per_call(
    chat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_NO_CLOSE", "1")
    holder = _Holder(_backend(env=("SCRIPTED_AGENT_NO_CLOSE",)))

    first, second = _pid(holder), _pid(holder)

    assert first[0] != second[0]  # a program of its own each time, as before #43
    assert first[1] == second[1] == 1
    assert holder.states == ["stopped", "starting", "stopped"]  # started once, to learn it


def test_a_program_that_does_not_start_fails_the_call(
    chat_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_AUTH", "1")
    holder = _Holder(_backend(env=("SCRIPTED_AGENT_AUTH",)))
    with pytest.raises(LlmError, match="wants you to sign in first"):
        holder.ask("hi")
