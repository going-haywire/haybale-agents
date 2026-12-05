"""A chat against the scripted ACP agent: start, stream, tool calls, permissions, cancel, exit."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from chat_support import last_text, make_chat, process_gone, until
from haybale_agents.chat.session import (
    FAILED,
    READY,
    RUNNING,
    STOPPED,
    ChatBusy,
    bridge_command,
)
from haybale_agents.chat.transcript import (
    ANSWERED,
    CANCELLED,
    NoticeEntry,
    PermissionEntry,
    TextEntry,
    ToolEntry,
)
from haybale_agents.chat.profiles import own_folder
from haywire.api import ensure_volume, list_volumes

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]


def _notices(chat) -> list[NoticeEntry]:
    return [e for e in chat.entries if isinstance(e, NoticeEntry)]


async def _ready(chat) -> None:
    chat.start(by="admin")
    await until(lambda: chat.status in (READY, FAILED))
    assert chat.status == READY, [n.text for n in _notices(chat)]


async def _turn(chat, text: str) -> None:
    chat.send(text, by="admin")
    await until(lambda: chat.status != RUNNING)


def test_it_starts_in_its_own_folder_made_again_if_missing_and_no_volume(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, seen = make_chat(chat_project)
        await _ready(chat)
        expected = chat_home / ".haywire" / "db" / "haybale_agents" / "volumes" / "scripted"
        assert chat.cwd == expected == own_folder("scripted")
        assert expected.is_dir()
        assert not [v for v in list_volumes() if v.key.startswith("haybale-agents:")]
        assert chat.agent_name == "Scripted agent 1.0"
        assert chat.started_by == "admin"
        assert seen and set(seen) == {"test"}
        chat.stop()
        await chat.wait_idle()
        expected.rmdir()  # someone removed it: the next start makes it again
        await _ready(chat)
        assert expected.is_dir()
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_the_bridge_is_the_only_mcp_server_and_no_fs_or_terminal_is_offered(
    loop_factory: Any, chat_home: Path, chat_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_SECRET", "s3cret")
    monkeypatch.setenv("LEAKED", "must not reach the agent")

    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        await _turn(chat, "/report")
        report = json.loads(last_text(chat))
        chat.stop()
        await chat.wait_idle()
        assert report["cwd"] == str(chat.cwd)
        assert report["mcp_servers"] == [
            {
                "name": "farmhand",
                "command": sys.executable,
                "args": [
                    "-m",
                    "haywire_studio",
                    "farmhand",
                    "bridge",
                    "--project",
                    str(chat_project),
                    "--principal",
                    "chat-test",
                ],
                "env": [
                    {"name": "FARMHAND_PRINCIPAL", "value": "chat-test"},
                    {"name": "HOME", "value": str(chat_home)},
                ],
            }
        ]
        assert report["capabilities"]["fs"] == {"readTextFile": False, "writeTextFile": False}
        assert report["capabilities"]["terminal"] is False
        assert report["env"] == {
            "FARMHAND_PRINCIPAL": "chat-test",
            "SCRIPTED_SECRET": "s3cret",
            "LEAKED": None,
            "SCRIPTED_LOCK": None,  # the profile names no recipe
        }

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_named_variable_the_studio_lacks_is_reported(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project, env=("SCRIPTED_ABSENT",))
        await _ready(chat)
        assert any("SCRIPTED_ABSENT" in n.text and n.tone == "warning" for n in chat.start_notes)
        chat.stop()
        await chat.wait_idle()
        assert chat.start_notes == []  # about a start; gone with the agent

    asyncio.run(run(), loop_factory=loop_factory)


def test_streamed_text_joins_into_one_answer(loop_factory: Any, chat_home: Path, chat_project: Path) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        await _turn(chat, "hello there")
        chat.stop()
        await chat.wait_idle()
        texts = [e for e in chat.entries if isinstance(e, TextEntry)]
        assert [(e.kind, e.text, e.by) for e in texts] == [
            ("user", "hello there", "admin"),
            ("agent", "hello there", None),
        ]
        assert texts[1].rev == 1  # the second chunk changed it in place

    asyncio.run(run(), loop_factory=loop_factory)


def test_tool_calls_show_with_their_latest_status(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        await _turn(chat, "/tool")
        chat.stop()
        await chat.wait_idle()
        tools = [e for e in chat.entries if isinstance(e, ToolEntry)]
        assert len(tools) == 1
        tool = tools[0]
        assert (tool.title, tool.tool_kind, tool.status) == ("Read the graph", "read", "completed")
        assert tool.raw_input == {"id": 7}
        assert tool.raw_output == {"nodes": 3}
        assert last_text(chat) == "done"

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_permission_waits_for_a_person_and_passes_the_chosen_option(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        chat.send("/permit", by="admin")
        await until(lambda: bool(chat.open_permissions()))
        card = chat.open_permissions()[0]
        assert card.title == "Write hello.txt"
        assert card.tool_kind == "edit"
        assert [(o.option_id, o.name, o.kind) for o in card.options] == [
            ("yes", "Allow once", "allow_once"),
            ("no", "Reject", "reject_once"),
        ]
        await asyncio.sleep(0.5)
        assert chat.open_permissions() == [card]  # nothing answers it by itself
        assert chat.status == RUNNING
        with pytest.raises(KeyError):
            chat.answer(card.id, "maybe", by="admin")
        chat.answer(card.id, "yes", by="admin")
        await until(lambda: chat.status == READY)
        chat.stop()
        await chat.wait_idle()
        assert (card.state, card.chosen, card.answered_by) == (ANSWERED, "yes", "admin")
        assert last_text(chat) == "chose yes"
        with pytest.raises(KeyError):
            chat.answer(card.id, "no")

    asyncio.run(run(), loop_factory=loop_factory)


def test_cancel_answers_an_open_permission_cancelled(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        chat.send("/permit")
        await until(lambda: bool(chat.open_permissions()))
        card = chat.open_permissions()[0]
        chat.cancel()
        assert card.state == CANCELLED
        await until(lambda: chat.status == READY)
        chat.stop()
        await chat.wait_idle()
        assert last_text(chat) == "chose cancelled"
        assert any(n.text == "Cancelled." for n in _notices(chat))

    asyncio.run(run(), loop_factory=loop_factory)


def test_cancel_stops_a_running_turn(loop_factory: Any, chat_home: Path, chat_project: Path) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        chat.send("/slow")
        await until(lambda: last_text(chat) == "working")
        with pytest.raises(ChatBusy):
            chat.send("another")
        chat.cancel()
        assert chat.cancelling
        await until(lambda: chat.status == READY, timeout=10)
        assert not chat.cancelling
        assert _notices(chat)[-1].text == "Cancelled."
        await _turn(chat, "again")  # the session goes on
        assert last_text(chat) == "again"
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_turn_the_agent_cancels_itself_is_not_called_cancelled(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        await _turn(chat, "/give-up")
        chat.stop()
        await chat.wait_idle()
        texts = [n.text for n in _notices(chat)]
        assert "The agent ended the turn." in texts
        assert "Cancelled." not in texts

    asyncio.run(run(), loop_factory=loop_factory)


def test_an_agent_that_exits_is_reported_with_its_log(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        chat.send("/exit")
        await until(lambda: chat.status == STOPPED)
        await chat.wait_idle()
        notice = _notices(chat)[-1]
        assert notice.tone == "warning"
        assert "code 3" in notice.text
        assert notice.detail is not None and "exiting on request" in notice.detail
        with pytest.raises(ChatBusy):
            chat.send("hello")

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_chatty_stderr_does_not_block_the_agent(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        await _turn(chat, "/stderr")
        assert last_text(chat) == "survived"
        assert chat.log_path.stat().st_size >= 300_000
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_an_agent_that_wants_a_login_says_so(
    loop_factory: Any, chat_home: Path, chat_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_AUTH", "1")

    async def run() -> None:
        chat, _ = make_chat(chat_project, env=("SCRIPTED_AGENT_AUTH",))
        chat.start()
        await until(lambda: chat.status == FAILED)
        await chat.wait_idle()
        message = _notices(chat)[-1]
        assert message.tone == "error"
        assert "sign in" in message.text and "scripted login" in message.text
        assert chat._proc is None

    asyncio.run(run(), loop_factory=loop_factory)


@pytest.mark.parametrize(
    ("changes", "project", "message"),
    [
        ({"command": ("no-such-agent-binary", "acp")}, True, "not on the studio's PATH"),
        ({}, False, "No project is open"),
    ],
)
def test_an_agent_that_cannot_start_says_why(
    loop_factory: Any, chat_home: Path, chat_project: Path, changes: dict, project: bool, message: str
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project if project else None, **changes)
        chat.start()
        await until(lambda: chat.status == FAILED)
        await chat.wait_idle()
        assert message in _notices(chat)[-1].text

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_volume_whose_folder_is_missing_keeps_the_agent_from_starting(
    loop_factory: Any, chat_home: Path, chat_project: Path, tmp_path: Path
) -> None:
    missing = tmp_path / "unmounted"
    ensure_volume("user:volume:elsewhere", label="Elsewhere", description="", location=missing)

    async def run() -> None:
        chat, _ = make_chat(chat_project, volume_key="user:volume:elsewhere")
        chat.start()
        await until(lambda: chat.status == FAILED)
        await chat.wait_idle()
        assert str(missing) in _notices(chat)[-1].text
        assert not missing.exists()

    asyncio.run(run(), loop_factory=loop_factory)


def test_an_agent_whose_principal_left_the_roster_does_not_start(
    loop_factory: Any, roster: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project, principal="chat-gone")
        chat.start()
        await until(lambda: chat.status == FAILED)
        await chat.wait_idle()
        assert "'chat-gone' is not in the roster" in _notices(chat)[-1].text
        assert chat._proc is None

    asyncio.run(run(), loop_factory=loop_factory)


def test_an_agent_starts_in_the_volume_its_profile_names(
    loop_factory: Any, chat_home: Path, chat_project: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "shared-work"
    folder.mkdir()
    ensure_volume("user:volume:work", label="Work", description="", location=folder)

    async def run() -> None:
        chat, _ = make_chat(chat_project, volume_key="user:volume:work")
        chat.start()
        await until(lambda: chat.status == READY)
        assert chat.cwd == folder
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_named_volume_that_is_missing_keeps_the_agent_from_starting(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project, volume_key="user:volume:nowhere")
        chat.start()
        await until(lambda: chat.status == FAILED)
        await chat.wait_idle()
        assert "user:volume:nowhere" in _notices(chat)[-1].text

    asyncio.run(run(), loop_factory=loop_factory)


def test_kill_ends_the_agent_and_what_it_started(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, seen = make_chat(chat_project)
        await _ready(chat)
        await _turn(chat, "/spawn")
        child = int(last_text(chat))
        assert chat._proc is not None
        agent = chat._proc.pid
        count = len(seen)
        chat.kill()
        await until(lambda: process_gone(agent) and process_gone(child), timeout=10)
        await chat.wait_idle()
        assert len(seen) == count  # a killed chat sends no more changes

    asyncio.run(run(), loop_factory=loop_factory)


def test_stop_ends_the_agent(loop_factory: Any, chat_home: Path, chat_project: Path) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        await _ready(chat)
        assert chat._proc is not None
        agent = chat._proc.pid
        chat.stop()
        await chat.wait_idle()
        assert chat.status == STOPPED
        assert _notices(chat)[-1].text == "Stopped."
        await until(lambda: process_gone(agent), timeout=10)

    asyncio.run(run(), loop_factory=loop_factory)


def test_start_can_send_a_first_prompt(loop_factory: Any, chat_home: Path, chat_project: Path) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project)
        chat.start(by="admin", then_send="first")
        await until(lambda: last_text(chat) == "first")
        await until(lambda: chat.status == READY)
        chat.stop()
        await chat.wait_idle()
        assert [e.text for e in chat.entries if isinstance(e, TextEntry) and e.kind == "user"] == ["first"]

    asyncio.run(run(), loop_factory=loop_factory)


def test_entries_are_plain_data() -> None:
    from dataclasses import asdict

    card = PermissionEntry(title="t")
    assert asdict(card)["kind"] == "permission"
    assert json.dumps(asdict(card))


def test_the_bridge_runs_in_the_projects_own_environment(chat_project: Path) -> None:
    (chat_project / "pyproject.toml").write_text("[project]\nname = 'p'\n", encoding="utf-8")
    command = bridge_command(chat_project, "chat-test")
    assert Path(command[0]).name.startswith("uv")
    assert command[1:] == [
        "--directory",
        str(chat_project),
        "run",
        "--frozen",
        "--quiet",
        "haywire",
        "farmhand",
        "bridge",
        "--project",
        str(chat_project),
        "--principal",
        "chat-test",
    ]


def test_without_a_project_environment_the_bridge_runs_on_the_studios_interpreter(
    chat_project: Path,
) -> None:
    assert bridge_command(chat_project, "chat-test")[:3] == [sys.executable, "-m", "haywire_studio"]


def test_with_neither_the_bridge_cannot_be_started(
    chat_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A studio run from a temporary uv environment outlives the environment's folder.
    monkeypatch.setattr(sys, "executable", str(chat_project / "gone" / "python"))
    with pytest.raises(Exception, match="no way to start the Farmhand bridge"):
        bridge_command(chat_project, "chat-test")


def test_the_bridge_is_checked_before_the_agent_starts(
    loop_factory: Any, chat_home: Path, chat_project: Path
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project, check_bridge=True)
        await _ready(chat)
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_bridge_that_cannot_start_keeps_the_agent_from_starting(
    loop_factory: Any, chat_home: Path, chat_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = [sys.executable, "-c", "import sys; sys.exit('no haywire_studio here')"]
    monkeypatch.setattr("haybale_agents.chat.session.bridge_command", lambda root, principal: broken)

    async def run() -> None:
        chat, _ = make_chat(chat_project, check_bridge=True)
        chat.start()
        await until(lambda: chat.status == FAILED)
        await chat.wait_idle()
        message = _notices(chat)[-1]
        assert message.tone == "error"
        assert "The Farmhand bridge does not start (exit 1): no haywire_studio here" in message.text
        assert chat._proc is None  # the agent was never started

    asyncio.run(run(), loop_factory=loop_factory)


def test_an_unknown_notification_is_not_logged_as_an_error(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    from acp import RequestError

    logger = logging.getLogger("acp.connection")
    with caplog.at_level(logging.ERROR, logger="acp.connection"):
        try:
            raise RequestError.method_not_found("auth/status_update")
        except RequestError:
            logger.exception("Unhandled error while handling notification method=%s", "auth/status_update")
        try:
            raise RequestError.internal_error({"x": 1})
        except RequestError:
            logger.exception("Unhandled error while handling notification method=%s", "session/update")
    assert [r.getMessage() for r in caplog.records] == [
        "Unhandled error while handling notification method=session/update"
    ]


@pytest.mark.timeout(10)
def test_waiting_for_idle_lets_a_finished_tasks_callback_run(loop_factory: Any) -> None:
    """A task that has finished but whose done callback is still queued (#27).

    Waiting on it again completed at once without yielding, so ``wait_idle`` spun and
    the callback that drops the task never ran.
    """

    async def finished() -> None:
        return None

    async def run() -> None:
        chat, _ = make_chat(None)
        chat._spawn(finished())
        await asyncio.sleep(0)  # the task runs and finishes; its done callback is queued after us
        assert all(task.done() for task in chat._tasks) and chat._tasks
        await chat.wait_idle(timeout=5)
        await asyncio.sleep(0)
        assert not chat._tasks

    asyncio.run(run(), loop_factory=loop_factory)


def test_a_chat_that_does_not_go_idle_names_the_task_left(loop_factory: Any) -> None:
    async def run() -> None:
        chat, _ = make_chat(None)
        never = asyncio.Event()
        chat._spawn(never.wait())
        with pytest.raises(
            TimeoutError, match=r"chat test: still running after 0.2 s: chat test: Event\.wait"
        ):
            await chat.wait_idle(timeout=0.2)
        never.set()
        await chat.wait_idle(timeout=5)

    asyncio.run(run(), loop_factory=loop_factory)
