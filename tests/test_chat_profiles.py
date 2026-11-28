"""The profiles file: what it holds, and the mistakes it refuses."""

from __future__ import annotations

from pathlib import Path

import pytest

from haybale_agents.chat.profiles import AgentProfile, ProfileError, load_profiles, profiles_path, volume_key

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


def test_a_profile_starts_in_its_own_volume() -> None:
    profile = AgentProfile("opencode", "OpenCode", ("opencode", "acp"), "chat-opencode")
    assert profile.volume == volume_key("opencode") == "haybale-agents:volume:opencode"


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
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nvolume = "x"\n', "unknown keys volume"),
        ('[agents.a]\ncommand = ["a"]\nprincipal = "p"\nlabel = ""\n', "'label' must be"),
    ],
)
def test_mistakes_are_refused_with_a_reason(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ProfileError, match=message):
        load_profiles(_write(tmp_path, text))
