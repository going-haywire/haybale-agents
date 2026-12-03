"""The profiles file: what it holds, and the mistakes it refuses."""

from __future__ import annotations

from pathlib import Path

import pytest

from haybale_agents.chat.profiles import (
    LOCKED,
    PROJECT_VOLUME,
    AgentProfile,
    ProfileError,
    delete_profile,
    load_profiles,
    profiles_path,
    save_profile,
    own_folder,
    volume_key,
)

pytestmark = pytest.mark.unit


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "profiles.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_missing_file_holds_no_profiles(tmp_path: Path) -> None:
    assert load_profiles(tmp_path / "absent.toml") == []


def test_the_file_lives_in_the_librarys_storage(chat_home: Path) -> None:
    assert profiles_path() == chat_home / ".haywire" / "db" / "haybale_agents" / "profiles.toml"


def test_profiles_are_read_in_file_order(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
[agents.opencode]
label = "OpenCode"
command = ["opencode", "acp"]
principal = "chat-opencode"
env = ["OPENCODE_CONFIG"]

[agents.goose]
command = ["goose", "acp"]
principal = " chat-goose "
""",
    )
    assert load_profiles(path) == [
        AgentProfile("opencode", "OpenCode", ("opencode", "acp"), "chat-opencode", ("OPENCODE_CONFIG",)),
        AgentProfile("goose", "goose", ("goose", "acp"), "chat-goose", ()),
    ]


def test_a_profile_starts_in_its_own_folder(chat_home: Path) -> None:
    profile = AgentProfile("opencode", "OpenCode", ("opencode", "acp"), "chat-opencode")
    assert profile.volume_key is None and profile.uses_own_folder
    assert (
        own_folder("opencode") == chat_home / ".haywire" / "db" / "haybale_agents" / "volumes" / "opencode"
    )


def test_the_volume_earlier_versions_named_for_its_folder_means_its_own_folder(tmp_path: Path) -> None:
    path = _write(tmp_path, f'[agents.a]\ncommand = ["a"]\nprincipal = "p"\nvolume = "{volume_key("a")}"\n')
    (profile,) = load_profiles(path)
    assert profile.volume_key is None and profile.uses_own_folder


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[agents.opencode\n", "profiles.toml"),
        ("[other]\nx = 1\n", "unknown top-level keys other"),
        ('agents = "x"\n', "'agents' must be a table"),
        ('[agents.Open]\ncommand = ["a"]\nprincipal = "p"\n', "lower case"),
        ('[agents.a]\nprincipal = "p"\n', "'command' must be a non-empty list"),
        ('[agents.a]\ncommand = []\nprincipal = "p"\n', "'command' must be a non-empty list"),
        ('[agents.a]\ncommand = "opencode acp"\nprincipal = "p"\n', "'command' must be a non-empty list"),
        ('[agents.a]\ncommand = ["a"]\n', "'principal' must name"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nenv = ["A B"]\n', "'env' must be a list"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nvolume = "x"\n', "'volume' must be a volume key"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nsandbox = true\n', "unknown keys sandbox"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nown_tools = "off"\n', "'own_tools' must be one of"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nlocal_only = "yes"\n', "'local_only' must be"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nlabel = ""\n', "'label' must be"),
        (
            '[agents.a]\ncommand = ["a"]\nprincipal = "p"\nmodel_runs = "cloud"\n',
            "'model_runs' must be one of",
        ),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nmodel_by = 3\n', "'model_by' must be one line"),
        (
            '[agents.a]\ncommand = ["a"]\nprincipal = "p"\nmodel_by = "a\\nb"\n',
            "'model_by' must be one line",
        ),
    ],
)
def test_mistakes_are_refused_with_a_reason(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ProfileError, match=message):
        load_profiles(_write(tmp_path, text))


def test_new_fields_default_to_own_folder_open_tools_and_local_only(tmp_path: Path) -> None:
    path = _write(tmp_path, '[agents.a]\ncommand = ["a"]\nprincipal = "p"\n')
    (profile,) = load_profiles(path)
    assert profile.volume_key is None and profile.uses_own_folder
    assert profile.own_tools == "open" and profile.tools_open
    assert profile.local_only is True
    assert profile.model_runs is None and profile.model_by == ""


def test_where_the_model_runs_is_written_only_when_said(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    said = AgentProfile(
        name="a",
        label="A",
        command=("a",),
        principal="p",
        model_runs="local",
        model_by="Ollama (localhost:11434)",
    )
    save_profile(said, path)
    text = path.read_text(encoding="utf-8")
    assert 'model_runs = "local"' in text and 'model_by = "Ollama (localhost:11434)"' in text
    assert load_profiles(path) == [said]
    save_profile(AgentProfile(name="a", label="A", command=("a",), principal="p"), path)
    assert "model_" not in path.read_text(encoding="utf-8")


def test_a_profile_can_start_in_another_volume(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        f'[agents.a]\ncommand = ["a"]\nprincipal = "p"\nvolume = "{PROJECT_VOLUME}"\n'
        'own_tools = "locked"\nlocal_only = false\n',
    )
    (profile,) = load_profiles(path)
    assert profile.volume_key == PROJECT_VOLUME and not profile.uses_own_folder
    # There the folder decides what the harness may do, so it counts as open whatever it declares.
    assert profile.own_tools == LOCKED and profile.tools_open
    assert profile.local_only is False


HAND_WRITTEN = """# Written by hand; the editor keeps this comment.
[agents.opencode]
label = "OpenCode"   # shown in the chat
command = ["opencode", "acp"]
principal = "chat-opencode"
"""


def test_saving_keeps_the_files_comments_and_other_profiles(tmp_path: Path) -> None:
    path = _write(tmp_path, HAND_WRITTEN)
    goose = AgentProfile("goose", "Goose", ("goose", "acp"), "chat-goose", own_tools=LOCKED)
    save_profile(goose, path, new=True)
    edited = AgentProfile("opencode", "OpenCode 2", ("opencode", "acp"), "chat-opencode", ("A_KEY",))
    save_profile(edited, path)
    text = path.read_text(encoding="utf-8")
    assert "# Written by hand; the editor keeps this comment." in text
    assert "# shown in the chat" in text
    assert load_profiles(path) == [edited, goose]


def test_saving_a_new_profile_refuses_a_taken_name(tmp_path: Path) -> None:
    path = _write(tmp_path, HAND_WRITTEN)
    with pytest.raises(ProfileError, match="exists already"):
        save_profile(AgentProfile("opencode", "X", ("x",), "p"), path, new=True)


def test_saving_drops_fields_back_at_their_default(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    first = AgentProfile("a", "A", ("a",), "p", ("X",), PROJECT_VOLUME, LOCKED, False)
    save_profile(first, path, new=True)
    plain = AgentProfile("a", "A", ("a",), "p")
    save_profile(plain, path)
    text = path.read_text(encoding="utf-8")
    assert "volume" not in text and "own_tools" not in text and "env" not in text
    assert "local_only = true" in text
    assert load_profiles(path) == [plain]


def test_a_wrong_profile_or_a_file_with_an_error_is_never_written(tmp_path: Path) -> None:
    path = _write(tmp_path, "[agents.x\n")
    with pytest.raises(ProfileError):
        save_profile(AgentProfile("a", "A", ("a",), "p"), path)
    with pytest.raises(ProfileError):
        delete_profile("x", path)
    assert path.read_text(encoding="utf-8") == "[agents.x\n"
    with pytest.raises(ProfileError, match="'command' must be"):
        save_profile(AgentProfile("a", "A", (), "p"), tmp_path / "new.toml")
    assert not (tmp_path / "new.toml").exists()


def test_deleting_removes_only_that_profile(tmp_path: Path) -> None:
    path = _write(tmp_path, HAND_WRITTEN)
    save_profile(AgentProfile("goose", "Goose", ("goose", "acp"), "chat-goose"), path, new=True)
    assert delete_profile("opencode", path)
    assert not delete_profile("opencode", path)
    assert [p.name for p in load_profiles(path)] == ["goose"]
