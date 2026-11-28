"""The conversation as Markdown, for the chat's copy button."""

from __future__ import annotations

import pytest

from haybale_agents.chat.transcript import (
    ANSWERED,
    NoticeEntry,
    PermissionChoice,
    PermissionEntry,
    TextEntry,
    ToolEntry,
    transcript_markdown,
)

pytestmark = pytest.mark.unit


def test_every_kind_of_entry_reads_as_markdown() -> None:
    entries = [
        NoticeEntry(text="Starting OpenCode…"),
        TextEntry(kind="user", text="Which graphs are open?", by="admin"),
        TextEntry(kind="thought", text="Search the tools.\nThen call one."),
        ToolEntry(
            tool_call_id="t1",
            title="execute",
            tool_kind="other",
            status="completed",
            raw_input={"code": "list()"},
            raw_output="0 graphs",
        ),
        TextEntry(kind="agent", text="No graph is open."),
        PermissionEntry(
            title="hello.txt",
            tool_kind="edit",
            options=[
                PermissionChoice("once", "Allow once", "allow_once"),
                PermissionChoice("reject", "Reject", "reject_once"),
            ],
            state=ANSWERED,
            chosen="reject",
            answered_by="admin",
        ),
        PermissionEntry(
            title="rm -rf", options=[PermissionChoice("no", "Reject", "reject_once")], state="cancelled"
        ),
        NoticeEntry(text="The agent exited (code 3).", tone="warning", detail="last log line"),
        TextEntry(kind="user", text="again"),
    ]
    assert transcript_markdown(entries, agent="OpenCode 2.4.2", title="Chat with OpenCode 2.4.2") == (
        "# Chat with OpenCode 2.4.2\n\n"
        "*Starting OpenCode…*\n\n"
        "**admin:**\n\nWhich graphs are open?\n\n"
        "> *Thinking:* Search the tools.\n> Then call one.\n\n"
        '- Tool: execute (other), completed\n  - input: `{"code": "list()"}`\n  - output: `0 graphs`\n\n'
        "**OpenCode 2.4.2:**\n\nNo graph is open.\n\n"
        "- Permission asked: hello.txt (edit); options Allow once, Reject; answered Reject by admin\n\n"
        "- Permission asked: rm -rf; options Reject; cancelled\n\n"
        "*The agent exited (code 3).*\n\n```text\nlast log line\n```\n\n"
        "**You:**\n\nagain\n"
    )


def test_long_tool_input_is_cut() -> None:
    entry = ToolEntry(tool_call_id="t", title="write", raw_input="x" * 1000)
    line = transcript_markdown([entry], agent="A").splitlines()[1]
    assert line.endswith("…`") and len(line) < 700
