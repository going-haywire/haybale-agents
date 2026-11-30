"""The stored conversation: its format, newer and broken files, atomic ordered writes."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from haybale_agents.chat.history import (
    FORMAT,
    FORMAT_VERSION,
    NEW_NAME,
    Conversation,
    ConversationStore,
    EntryCache,
    HistoryError,
    check_title,
    from_dict,
)
from haybale_agents.chat.transcript import (
    ANSWERED,
    OPEN,
    WITHDRAWN,
    EntryError,
    NoticeEntry,
    PermissionChoice,
    PermissionEntry,
    TextEntry,
    ToolEntry,
    entry_from_dict,
    entry_to_dict,
)

pytestmark = [pytest.mark.unit]


def _conversation(**changes: object) -> Conversation:
    fields: dict[str, object] = {
        "agent": "opencode",
        "project": "/work/project",
        "entries": [
            NoticeEntry(text="Starting OpenCode…"),
            TextEntry(kind="user", text="Tidy the mixer graph\nand more", by="ada"),
            TextEntry(kind="thought", text="hmm"),
            TextEntry(kind="agent", text="Done."),
            ToolEntry(
                tool_call_id="t1", title="Read", tool_kind="read", status="completed", raw_input={"id": 7}
            ),
            PermissionEntry(
                title="Write",
                options=[PermissionChoice("yes", "Allow once", "allow_once")],
                state=ANSWERED,
                chosen="yes",
                answered_by="ada",
            ),
            NoticeEntry(text="Oops", tone="error", detail="log tail"),
        ],
    }
    fields.update(changes)
    return Conversation(**fields)  # type: ignore[arg-type]


def _data(conversation: Conversation) -> dict[str, object]:
    return EntryCache().to_dict(conversation, conversation.entries)


def test_every_entry_kind_survives_the_round_trip_without_its_id_and_rev() -> None:
    conversation = _conversation(session_id="ses_1", agent_name="OpenCode", title=None)
    data = json.loads(json.dumps(_data(conversation)))
    assert data["format"] == FORMAT and data["version"] == FORMAT_VERSION == 1
    assert all("id" not in e and "rev" not in e for e in data["entries"])
    back = from_dict(data)
    assert back.id == conversation.id and back.session_id == "ses_1" and back.project == "/work/project"
    assert [entry_to_dict(e) for e in back.entries] == [entry_to_dict(e) for e in conversation.entries]
    assert {e.id for e in back.entries}.isdisjoint({e.id for e in conversation.entries})


def test_a_permission_left_open_comes_back_withdrawn() -> None:
    conversation = _conversation(entries=[PermissionEntry(title="Write", state=OPEN)])
    (entry,) = from_dict(_data(conversation)).entries
    assert isinstance(entry, PermissionEntry) and entry.state == WITHDRAWN


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"kind": "video"}, "unknown entry kind"),
        ({"kind": "user", "text": "x", "at": "t", "colour": "red"}, "unknown fields colour"),
        ({"kind": "user", "text": 3, "at": "t"}, "'text' must be a string"),
        ({"kind": "tool", "at": "t"}, "incomplete"),
        ({"kind": "permission", "at": "t", "options": [{"name": "x"}]}, "option"),
        ("user", "must be an object"),
    ],
)
def test_an_entry_this_version_cannot_read_is_refused(data: object, message: str) -> None:
    with pytest.raises(EntryError, match=message):
        entry_from_dict(data)


def test_the_name_is_the_admins_then_the_agents_then_the_first_prompt() -> None:
    conversation = _conversation()
    assert conversation.name == "Tidy the mixer graph"
    conversation.agent_title = "Mixer tidy-up"
    assert conversation.name == "Mixer tidy-up"
    conversation.title = "Ada's name"
    assert conversation.name == "Ada's name"
    assert Conversation(agent="x").name == NEW_NAME
    long = Conversation(agent="x", entries=[TextEntry(kind="user", text="y" * 100)])
    assert long.name == "y" * 60 + "…"


def test_a_name_is_one_line_of_at_most_120_characters() -> None:
    assert check_title("  Mine  ") == "Mine"
    assert check_title("   ") is None
    with pytest.raises(HistoryError):
        check_title("two\nlines")
    with pytest.raises(HistoryError):
        check_title("x" * 121)


def test_a_write_is_atomic_and_readable_by_the_user_alone(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations")
    conversation = _conversation()
    store.write(_data(conversation), 1)
    path = store.path(conversation.id)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert [p.name for p in path.parent.iterdir()] == [path.name]  # no temporary file left
    listing = store.list("opencode")
    assert [c.id for c in listing.conversations] == [conversation.id]
    assert store.list("goose").conversations == []


def test_an_older_write_never_replaces_a_newer_one(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    conversation = _conversation()
    conversation.title = "newer"
    store.write(_data(conversation), 5)
    conversation.title = "older"
    store.write(_data(conversation), 3)
    stored = store.get(conversation.id)
    assert stored is not None and stored.title == "newer"


def test_a_deleted_conversation_is_not_written_again(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    conversation = _conversation()
    store.write(_data(conversation), 1)
    assert store.delete(conversation.id)
    store.write(_data(conversation), 2)  # a write that was still on its way
    assert not store.path(conversation.id).exists()
    assert not store.delete(conversation.id)


def test_a_file_of_a_newer_version_stays_in_place_and_is_counted(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    data = _data(_conversation())
    data["version"] = FORMAT_VERSION + 1
    data["entries"] = [{"kind": "video"}]
    path = store.path(str(data["id"]))
    path.write_text(json.dumps(data), encoding="utf-8")
    listing = store.list("opencode")
    assert listing.conversations == [] and listing.newer == 1 and listing.set_aside == []
    assert store.list("goose").newer == 0
    assert path.read_text(encoding="utf-8") == json.dumps(data)  # untouched


@pytest.mark.parametrize("text", ["{not json", json.dumps({"format": FORMAT, "version": 1, "agent": 3})])
def test_a_broken_file_is_set_aside_and_never_overwritten(tmp_path: Path, text: str) -> None:
    store = ConversationStore(tmp_path)
    conversation_id = "a" * 32
    store.path(conversation_id).write_text(text, encoding="utf-8")
    listing = store.list()
    assert listing.conversations == []
    (aside,) = listing.set_aside
    assert (
        aside.name.startswith(f"{conversation_id}.unreadable-") and aside.read_text(encoding="utf-8") == text
    )
    assert not store.path(conversation_id).exists()
    assert store.list().set_aside == [aside]  # still reported, and not read again


def test_other_files_in_the_folder_are_ignored(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("mine", encoding="utf-8")
    (tmp_path / "x.json").write_text("{", encoding="utf-8")
    listing = ConversationStore(tmp_path).list()
    assert listing.conversations == [] and listing.set_aside == []
    assert (tmp_path / "x.json").exists()


def test_a_listing_reads_a_file_again_only_when_it_changed(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    conversation = _conversation()
    store.write(_data(conversation), 1)
    (first,) = store.list().conversations
    assert store.list().conversations[0] is first
    conversation.title = "renamed"
    store.write(_data(conversation), 2)
    (second,) = store.list().conversations
    assert second is not first and second.title == "renamed"


def test_delete_agent_removes_only_that_agents_conversations(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path)
    for agent in ("opencode", "opencode", "goose"):
        store.write(_data(_conversation(agent=agent)), 1)
    assert store.delete_agent("opencode") == 2
    assert [c.agent for c in store.list().conversations] == ["goose"]
