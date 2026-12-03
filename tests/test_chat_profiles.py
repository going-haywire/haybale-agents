"""The profiles file: what it holds, and the mistakes it refuses."""

from __future__ import annotations

from pathlib import Path

import pytest

from haybale_agents.chat.profiles import (
    OPEN,
    PROJECT_VOLUME,
    SANDBOXED,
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
program = "opencode"
principal = "chat-opencode"
env = ["OPENROUTER_API_KEY"]

[agents.gemini]
command = ["gemini", "--acp"]
principal = " chat-gemini "
""",
    )
    assert load_profiles(path) == [
        AgentProfile(
            "opencode",
            "OpenCode",
            "chat-opencode",
            program="opencode",
            sandboxed=True,
            env=("OPENROUTER_API_KEY",),
        ),
        AgentProfile("gemini", "gemini", "chat-gemini", command=("gemini", "--acp")),
    ]


def test_a_program_is_sandboxed_by_default_and_another_program_is_open(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        '[agents.oc]\nprogram = "opencode"\nprincipal = "p"\n\n[agents.g]\ncommand = ["g"]\nprincipal = "p"\n',
    )
    oc, g = load_profiles(path)
    assert oc.sandboxed and not oc.tools_open and oc.mode == SANDBOXED
    assert not g.sandboxed and g.tools_open and g.mode == OPEN


def test_haywire_knows_a_programs_command_and_path_replaces_only_its_executable() -> None:
    opencode = AgentProfile("oc", "OC", "p", program="opencode", sandboxed=True)
    assert opencode.argv == ("opencode", "acp")
    moved = AgentProfile("oc", "OC", "p", program="opencode", path="/opt/bin/opencode")
    assert moved.argv == ("/opt/bin/opencode", "acp")
    other = AgentProfile("g", "G", "p", command=("gemini", "--acp"))
    assert other.argv == ("gemini", "--acp")


def test_a_profile_starts_in_its_own_folder(chat_home: Path) -> None:
    profile = AgentProfile("opencode", "OpenCode", "chat-opencode", program="opencode", sandboxed=True)
    assert profile.volume_key is None and profile.uses_own_folder
    assert (
        own_folder("opencode") == chat_home / ".haywire" / "db" / "haybale_agents" / "volumes" / "opencode"
    )


def test_the_volume_earlier_versions_named_for_its_folder_means_its_own_folder(tmp_path: Path) -> None:
    path = _write(
        tmp_path, f'[agents.a]\nprogram = "opencode"\nprincipal = "p"\nvolume = "{volume_key("a")}"\n'
    )
    (profile,) = load_profiles(path)
    assert profile.volume_key is None and profile.uses_own_folder and profile.sandboxed


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[agents.opencode\n", "profiles.toml"),
        ("[other]\nx = 1\n", "unknown top-level keys other"),
        ('agents = "x"\n', "'agents' must be a table"),
        ('[agents.Open]\ncommand = ["a"]\nprincipal = "p"\n', "lower case"),
        ('[agents.a]\nprincipal = "p"\n', "name a program Haywire has a recipe for"),
        ('[agents.a]\ncommand = []\nprincipal = "p"\n', "'command' must be a non-empty list"),
        ('[agents.a]\ncommand = "opencode acp"\nprincipal = "p"\n', "'command' must be a non-empty list"),
        ('[agents.a]\ncommand = ["a"]\n', "'principal' must name"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nenv = ["A B"]\n', "'env' must be a list"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nvolume = "x"\n', "'volume' must be a volume key"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nsandbox = true\n', "unknown keys sandbox"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nlocal_only = "yes"\n', "'local_only' must be"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nlabel = ""\n', "'label' must be"),
        ('[agents.a]\nprogram = "gemini"\nprincipal = "p"\n', "'program' must be one of opencode, claude"),
        ('[agents.a]\nprogram = 3\nprincipal = "p"\n', "'program' must be one of"),
        (
            '[agents.a]\nprogram = "opencode"\ncommand = ["opencode", "acp"]\nprincipal = "p"\n',
            "'program' and 'command' cannot both be given",
        ),
        ('[agents.a]\nprogram = "opencode"\nsandboxed = "yes"\nprincipal = "p"\n', "'sandboxed' must be"),
        (
            '[agents.a]\ncommand = ["a"]\nsandboxed = true\nprincipal = "p"\n',
            "'sandboxed = true' needs a program Haywire has a recipe for",
        ),
        (
            '[agents.a]\nprogram = "opencode"\npath = "bin/opencode"\nprincipal = "p"\n',
            "'path' must be the absolute",
        ),
        ('[agents.a]\ncommand = ["a"]\npath = "/opt/a"\nprincipal = "p"\n', "'path' is for a program"),
        (
            f'[agents.a]\nprogram = "opencode"\nvolume = "{PROJECT_VOLUME}"\nprincipal = "p"\n',
            "'volume' needs sandboxed = false",
        ),
        (
            '[agents.a]\nprogram = "opencode"\nenv = ["OPENCODE_CONFIG_CONTENT"]\nprincipal = "p"\n',
            "sets OPENCODE_CONFIG_CONTENT itself",
        ),
    ],
)
def test_mistakes_are_refused_with_a_reason(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ProfileError, match=message):
        load_profiles(_write(tmp_path, text))


def test_an_open_program_may_pass_its_recipes_variables_and_start_in_a_volume(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        f'[agents.a]\nprogram = "opencode"\nsandboxed = false\nvolume = "{PROJECT_VOLUME}"\n'
        'env = ["OPENCODE_CONFIG_CONTENT"]\nprincipal = "p"\nlocal_only = false\n',
    )
    (profile,) = load_profiles(path)
    assert profile.volume_key == PROJECT_VOLUME and not profile.uses_own_folder
    assert profile.tools_open and profile.env == ("OPENCODE_CONFIG_CONTENT",)
    assert profile.local_only is False


# -- the old format: refused, with what to change ------------------------------------


@pytest.mark.parametrize(
    ("table", "says"),
    [
        (
            'command = ["opencode", "acp"]\nrecipe = "opencode"\nown_tools = "locked"',
            [
                'replace recipe and own_tools with program = "opencode" and sandboxed = true',
                "remove command: Haywire knows the program's command",
            ],
        ),
        (
            'command = ["/opt/bin/codex-acp"]\nrecipe = "codex"\nown_tools = "sandboxed"',
            ['program = "codex" and sandboxed = true', 'add path = "/opt/bin/codex-acp"'],
        ),
        (
            f'command = ["goose", "acp"]\nrecipe = "goose"\nown_tools = "locked"\nvolume = "{PROJECT_VOLUME}"',
            ['program = "goose" and sandboxed = false'],
        ),
        (
            'command = ["opencode", "acp"]\nrecipe = "opencode"',
            ['program = "opencode" and sandboxed = false'],
        ),
        (
            'command = ["gemini", "--acp"]\nown_tools = "locked"',
            ["remove own_tools: an agent with a command of its own is Open"],
        ),
        (
            'command = ["a"]\nmodel_runs = "provider"\nmodel_by = "OpenAI"',
            ["remove model_runs and model_by: they had no function"],
        ),
    ],
    ids=["sandboxed", "outside PATH", "in a volume", "open", "declared lock", "model fields"],
)
def test_an_old_file_is_refused_with_what_to_change(tmp_path: Path, table: str, says: list[str]) -> None:
    path = _write(tmp_path, f'[agents.a]\nprincipal = "p"\n{table}\n')
    with pytest.raises(ProfileError) as refused:
        load_profiles(path)
    message = str(refused.value)
    assert message.startswith("[agents.a] is in the old format of profiles.toml")
    for part in says:
        assert part in message, message


def test_an_old_file_is_never_written_over(tmp_path: Path) -> None:
    old = '[agents.a]\ncommand = ["opencode", "acp"]\nprincipal = "p"\nrecipe = "opencode"\nown_tools = "locked"\n'
    path = _write(tmp_path, old)
    with pytest.raises(ProfileError, match="old format"):
        save_profile(AgentProfile("b", "B", "p", program="goose", sandboxed=True), path, new=True)
    assert path.read_text(encoding="utf-8") == old


def test_the_file_says_sandboxed_or_open_directly(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_profile(AgentProfile("oc", "OC", "p", program="opencode", sandboxed=True), path, new=True)
    save_profile(AgentProfile("g", "G", "p", command=("gemini", "--acp")), path, new=True)
    text = path.read_text(encoding="utf-8")
    assert 'program = "opencode"\nsandboxed = true\n' in text
    assert 'sandboxed = false\ncommand = ["gemini", "--acp"]' in text
    assert "recipe" not in text and "own_tools" not in text and "model_" not in text


HAND_WRITTEN = """# Written by hand; the editor keeps this comment.
[agents.opencode]
label = "OpenCode"   # shown in the chat
program = "opencode"
principal = "chat-opencode"
"""


def test_saving_keeps_the_files_comments_and_other_profiles(tmp_path: Path) -> None:
    path = _write(tmp_path, HAND_WRITTEN)
    goose = AgentProfile("goose", "Goose", "chat-goose", program="goose", sandboxed=True)
    save_profile(goose, path, new=True)
    edited = AgentProfile("opencode", "OpenCode 2", "chat-opencode", program="opencode", env=("A_KEY",))
    save_profile(edited, path)
    text = path.read_text(encoding="utf-8")
    assert "# Written by hand; the editor keeps this comment." in text
    assert "# shown in the chat" in text
    assert load_profiles(path) == [edited, goose]


def test_saving_a_new_profile_refuses_a_taken_name(tmp_path: Path) -> None:
    path = _write(tmp_path, HAND_WRITTEN)
    with pytest.raises(ProfileError, match="exists already"):
        save_profile(AgentProfile("opencode", "X", "p", command=("x",)), path, new=True)


def test_saving_drops_fields_back_at_their_default(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    first = AgentProfile(
        "a",
        "A",
        "p",
        program="opencode",
        path="/opt/oc",
        env=("X",),
        volume_key=PROJECT_VOLUME,
        local_only=False,
    )
    save_profile(first, path, new=True)
    plain = AgentProfile("a", "A", "p", program="opencode")
    save_profile(plain, path)
    text = path.read_text(encoding="utf-8")
    assert "volume" not in text and "path" not in text and "env" not in text
    assert "local_only = true" in text and "sandboxed = false" in text
    assert load_profiles(path) == [plain]


def test_a_wrong_profile_or_a_file_with_an_error_is_never_written(tmp_path: Path) -> None:
    path = _write(tmp_path, "[agents.x\n")
    with pytest.raises(ProfileError):
        save_profile(AgentProfile("a", "A", "p", command=("a",)), path)
    with pytest.raises(ProfileError):
        delete_profile("x", path)
    assert path.read_text(encoding="utf-8") == "[agents.x\n"
    with pytest.raises(ProfileError, match="'command' must be"):
        save_profile(AgentProfile("a", "A", "p"), tmp_path / "new.toml")
    with pytest.raises(ProfileError, match="'sandboxed = true' needs a program"):
        save_profile(AgentProfile("a", "A", "p", command=("a",), sandboxed=True), tmp_path / "new.toml")
    assert not (tmp_path / "new.toml").exists()


def test_deleting_removes_only_that_profile(tmp_path: Path) -> None:
    path = _write(tmp_path, HAND_WRITTEN)
    save_profile(
        AgentProfile("goose", "Goose", "chat-goose", program="goose", sandboxed=True), path, new=True
    )
    assert delete_profile("opencode", path)
    assert not delete_profile("opencode", path)
    assert [p.name for p in load_profiles(path)] == ["goose"]
