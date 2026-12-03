"""Recipes: when one applies, what it sets for each harness, and what reaches the agent."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from chat_support import SCRIPTED_RECIPE, last_text, make_chat, until
from haybale_agents.chat.access import agent_tier
from haybale_agents.chat.harnesses import HARNESSES, FOUND, Finding
from haybale_agents.chat.profiles import (
    PROJECT_VOLUME,
    AgentProfile,
    load_profiles,
    save_profile,
)
from haybale_agents.chat.recipes import (
    BRIDGE_SERVER_NAME,
    GOOSE_OFF,
    RECIPES,
    SESSION_TITLE,
    Recipe,
    codex_servers,
    folder_settings_in,
    goose_config,
    goose_user_config,
    mode_text,
    mode_words,
    recipe_folder,
    recipe_for,
    start_notice,
)
from haybale_agents.chat.session import FAILED, READY, RUNNING
from haybale_agents.chat.transcript import NoticeEntry
from haybale_agents.states.chat_state import ChatState
from haywire.api.workbench import AccessTier

pytestmark = [pytest.mark.unit, pytest.mark.timeout(90)]


def _profile(**changes: Any) -> AgentProfile:
    fields: dict[str, Any] = {
        "name": "a",
        "label": "A",
        "principal": "chat-view",
        "program": "opencode",
        "sandboxed": True,
    }
    fields.update(changes)
    return AgentProfile(**fields)


# -- when a recipe applies -----------------------------------------------------


def test_a_recipe_applies_to_a_sandboxed_program() -> None:
    assert recipe_for(_profile()) is RECIPES["opencode"]


@pytest.mark.parametrize(
    "changes",
    [
        {"program": None, "sandboxed": False, "command": ("opencode", "acp")},
        {"sandboxed": False},
        {"sandboxed": False, "volume_key": PROJECT_VOLUME},
    ],
    ids=["another program", "open", "open in a volume"],
)
def test_no_recipe_applies_otherwise(changes: dict[str, Any]) -> None:
    assert recipe_for(_profile(**changes)) is None


def test_an_open_agent_counts_as_at_least_edit() -> None:
    principals = [type("P", (), {"name": "chat-view", "tier": AccessTier.VIEW})()]
    assert agent_tier(_profile(), principals) is AccessTier.VIEW  # type: ignore[arg-type]
    for open_agent in (_profile(sandboxed=False), _profile(sandboxed=False, volume_key=PROJECT_VOLUME)):
        assert open_agent.tools_open
        assert agent_tier(open_agent, principals) is AccessTier.EDIT  # type: ignore[arg-type]


def test_each_recipe_knows_its_programs_acp_command() -> None:
    assert {key: recipe.command for key, recipe in RECIPES.items() if key != "scripted"} == {
        "opencode": ("opencode", "acp"),
        "claude": ("claude-agent-acp",),
        "codex": ("codex-acp",),
        "goose": ("goose", "acp"),
    }


# -- what each recipe sets ---------------------------------------------------------


def test_opencode_denies_everything_but_code_mode_and_the_bridge() -> None:
    env = RECIPES["opencode"].environment(_profile())
    config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert config["permissions"] == [
        {"action": "*", "resource": "*", "effect": "deny"},
        {"action": "execute", "resource": "*", "effect": "allow"},
        {"action": f"{BRIDGE_SERVER_NAME}_*", "resource": "*", "effect": "allow"},
    ]
    assert set(env) == set(RECIPES["opencode"].env_names)


def test_claude_code_asks_for_no_built_in_tools_and_disallows_them_by_name() -> None:
    recipe = RECIPES["claude"]
    assert recipe.environment(_profile(program="claude")) == {}
    options = recipe.meta["claudeCode"]["options"]
    assert options["tools"] == []
    assert {"Bash", "Read", "Write", "Edit", "WebFetch", "WebSearch", "Agent"} <= set(
        options["disallowedTools"]
    )
    assert options["strictMcpConfig"] is True  # the servers of the user's own settings stay away


def test_codex_turns_its_shell_and_web_search_off_in_a_read_only_sandbox(chat_home: Path) -> None:
    recipe = RECIPES["codex"]
    env = recipe.environment(_profile(program="codex"))
    config = json.loads(env["CODEX_CONFIG"])
    assert config["features"] == {"shell_tool": False}
    assert config["web_search"] == "disabled"
    assert config["sandbox_mode"] == "read-only"
    assert env["INITIAL_AGENT_MODE"] == "read-only"
    assert recipe.names_session  # untitled, Codex names it with the user's own settings, shell included
    assert "mcp_servers" not in config  # the user has none


def _codex_settings(folder: Path, text: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.toml").write_text(text, encoding="utf-8")


def test_codex_switches_each_mcp_server_of_the_users_settings_off_by_name(chat_home: Path) -> None:
    _codex_settings(
        chat_home / ".codex",
        'model = "o4"\n[mcp_servers.files]\ncommand = "fs"\n[mcp_servers.docs]\nurl = "http://x"\n',
    )
    env = RECIPES["codex"].environment(_profile(program="codex"))
    config = json.loads(env["CODEX_CONFIG"])
    assert config["mcp_servers"] == {"docs": {"enabled": False}, "files": {"enabled": False}}
    assert config["features"] == {"shell_tool": False}


def test_codex_reads_codex_home_only_when_the_profile_passes_it(
    chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _codex_settings(chat_home / ".codex", "[mcp_servers.home]\ncommand = 'h'\n")
    _codex_settings(tmp_path / "elsewhere", "[mcp_servers.elsewhere]\ncommand = 'e'\n")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "elsewhere"))
    assert codex_servers(_profile(program="codex")) == ["home"]  # the agent would not get CODEX_HOME
    assert codex_servers(_profile(program="codex", env=("CODEX_HOME",))) == ["elsewhere"]


def test_codex_settings_that_cannot_be_read_stop_the_recipe(chat_home: Path) -> None:
    _codex_settings(chat_home / ".codex", "[mcp_servers\n")
    with pytest.raises(ValueError, match="config.toml cannot be read"):
        RECIPES["codex"].environment(_profile(program="codex"))


def test_goose_gets_a_config_of_its_own_in_haywires_storage(chat_home: Path) -> None:
    user = chat_home / ".config" / "goose" / "config.yaml"
    user.parent.mkdir(parents=True)
    user.write_text(
        "GOOSE_PROVIDER: ollama\nGOOSE_MODEL: 'qwen3:8b'   # the model\nOPENAI_API_KEY: sk-secret\n"
        "extensions:\n  developer:\n    enabled: true\n",
        encoding="utf-8",
    )
    profile = _profile(program="goose")
    env = RECIPES["goose"].environment(profile)
    folder = recipe_folder(profile)
    assert env == {"GOOSE_PATH_ROOT": str(folder)}
    assert folder == chat_home / ".haywire" / "db" / "haybale_agents" / "recipes" / "a"
    written = (folder / "config" / "config.yaml").read_text(encoding="utf-8")
    assert 'GOOSE_PROVIDER: "ollama"' in written
    assert 'GOOSE_MODEL: "qwen3:8b"' in written
    assert "sk-secret" not in written
    for name, kind in GOOSE_OFF.items():
        assert f"  {name}:\n    enabled: false\n    type: {kind}\n" in written
    assert {"developer", "extensionmanager", "summon", "analyze"} <= set(GOOSE_OFF)
    assert "enabled: true" not in written
    assert user.read_text(encoding="utf-8").startswith("GOOSE_PROVIDER")  # the user's file is unchanged


def test_goose_reads_the_users_config_where_goose_does(
    chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert goose_user_config() == chat_home / ".config" / "goose" / "config.yaml"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    if sys.platform != "win32":
        assert goose_user_config() == tmp_path / "xdg" / "goose" / "config.yaml"
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    assert goose_user_config() == tmp_path / "roaming" / "Block" / "goose" / "config" / "config.yaml"


def test_goose_keeps_no_value_that_is_not_a_plain_word() -> None:
    written = goose_config("GOOSE_MODEL: a model\nGOOSE_PROVIDER: 'x\"y'\n", _profile(program="goose"))
    assert "GOOSE_MODEL" not in written and "GOOSE_PROVIDER" not in written


# -- which versions -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "version", "checked"),
    [
        ("OpenCode", "2.4.3", True),
        ("OpenCode", "v2.4.0", True),
        ("OpenCode", "2.5.0", False),
        ("Other", "2.4.3", False),
        ("OpenCode", None, False),
    ],
)
def test_a_recipe_counts_as_checked_only_with_the_versions_it_names(
    name: str, version: str | None, checked: bool
) -> None:
    assert RECIPES["opencode"].checked_with(name, version) is checked


@pytest.mark.parametrize(
    ("version", "checked"),
    [
        ("0.113.0", True),
        ("v0.113.2", True),
        ("claude-agent-acp 0.113.0", True),
        ("0.114.0", False),
        ("", False),
    ],
)
def test_the_search_compares_the_version_it_found(version: str, checked: bool) -> None:
    assert RECIPES["claude"].checked_version(version) is checked


def test_a_recipe_never_checked_live_says_so() -> None:
    recipe = Recipe("x", "X", ("x",), "its tools")
    assert not recipe.checked_with("X", "1.0")
    assert recipe.checked_text == "not checked live yet"


# -- what the editor and the chat say ---------------------------------------------------------


def test_the_rows_words_say_sandboxed_or_open() -> None:
    assert mode_words(_profile()) == "sandboxed"
    assert mode_words(_profile(program="codex")) == "sandboxed"
    assert mode_words(_profile(sandboxed=False)) == "open"
    assert mode_words(_profile(sandboxed=False, volume_key=PROJECT_VOLUME)) == "open · from folder"
    other = _profile(program=None, sandboxed=False, command=("gemini", "--acp"))
    assert mode_words(other) == "open"


def test_the_tooltip_says_what_each_case_lets_the_agent_do() -> None:
    assert mode_text(_profile()).startswith(
        "Sandboxed: Haywire's OpenCode recipe turns off every built-in tool"
    )
    assert (
        mode_text(_profile(sandboxed=False))
        == "Open: its own tools (shell, files, web), as its settings allow."
    )
    assert mode_text(_profile(sandboxed=False, volume_key=PROJECT_VOLUME)).startswith(
        f"Open, from folder: its own tools are what {PROJECT_VOLUME} sets up"
    )
    other = _profile(program=None, sandboxed=False, command=("gemini", "--acp"))
    assert mode_text(other).startswith("Open: Haywire does not restrict another program")


def test_the_start_notice_says_sandboxed_or_open_and_whether_the_recipe_is_checked() -> None:
    text, tone = start_notice(_profile(), "OpenCode", "2.4.3")
    assert tone == "info" and text.startswith("Sandboxed: ") and "turned off every built-in tool" in text
    assert "checked with OpenCode 2.4" in text
    text, tone = start_notice(_profile(), "OpenCode", "3.0.0")
    assert tone == "warning" and "not checked with OpenCode 3.0.0" in text
    text, tone = start_notice(_profile(sandboxed=False), "OpenCode", "2.4.3")
    assert tone == "info" and text.startswith("Open: its own tools")
    text, tone = start_notice(_profile(sandboxed=False, volume_key=PROJECT_VOLUME), "OpenCode", "2.4.3")
    assert tone == "info" and text.startswith("Open, from folder:") and "Haywire adds nothing" in text
    other = _profile(program=None, sandboxed=False, command=("gemini", "--acp"))
    text, tone = start_notice(other, "gemini", "1.0")
    assert tone == "info" and "Haywire does not restrict this program" in text


def test_folder_settings_are_found_by_the_harnesss_own_paths(tmp_path: Path) -> None:
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    (tmp_path / "opencode.json").write_text("{}", encoding="utf-8")
    assert folder_settings_in("claude", tmp_path) == [".claude/settings.json"]
    assert folder_settings_in("opencode", tmp_path) == ["opencode.json"]
    assert folder_settings_in("goose", tmp_path) == []
    assert folder_settings_in(None, tmp_path) == []


def test_a_folder_the_studio_may_not_enter_has_no_settings_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "opencode.json").write_text("{}", encoding="utf-8")
    exists = Path.exists

    def guarded(path: Path, *args: Any, **kwargs: Any) -> bool:
        if path.name == ".opencode":
            raise PermissionError(13, "Permission denied", str(path))
        return exists(path, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", guarded)
    assert folder_settings_in("opencode", tmp_path) == ["opencode.json"]


# -- the profiles file ---------------------------------------------------------------


def test_a_new_agent_from_the_search_is_its_program_sandboxed() -> None:
    harness = {h.id: h for h in HARNESSES}
    assert [h.id for h in HARNESSES] == ["opencode", "claude", "codex", "goose"]
    opencode = Finding(harness["opencode"], FOUND).profile()
    assert opencode.program == "opencode" and opencode.sandboxed and opencode.command == ()
    codex = Finding(harness["codex"], FOUND).profile({"codex"})
    assert codex.name == "codex-2" and codex.program == "codex" and codex.sandboxed


def test_a_program_outside_path_keeps_its_recipe(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_profile(_profile(program="claude", path="/opt/bin/claude-agent-acp"), path, new=True)
    (profile,) = load_profiles(path)
    assert profile.argv == ("/opt/bin/claude-agent-acp",)
    assert recipe_for(profile) is RECIPES["claude"]


# -- what reaches the agent --------------------------------------------------------------------

SCRIPTED = SCRIPTED_RECIPE
"""The scripted agent's recipe, which the suite registers for every test (``conftest``)."""


def _notices(chat: Any) -> list[NoticeEntry]:
    return [e for e in chat.entries if isinstance(e, NoticeEntry)]


async def _report(chat: Any) -> dict[str, Any]:
    chat.send("/report", by="ada")
    await until(lambda: chat.status != RUNNING)
    return json.loads(last_text(chat))


@pytest.mark.parametrize("sandboxed", [True, False], ids=["sandboxed", "open"])
def test_the_recipe_reaches_the_agent_through_its_environment_and_session(
    loop_factory: Any, chat_home: Path, chat_project: Path, sandboxed: bool
) -> None:
    async def run() -> None:
        chat, _ = make_chat(chat_project, program="scripted", command=(), sandboxed=sandboxed)
        chat.start(by="ada")
        await until(lambda: chat.status in (READY, FAILED))
        assert chat.status == READY, [n.text for n in _notices(chat)]
        report = await _report(chat)
        if sandboxed:
            assert report["env"]["SCRIPTED_LOCK"] == "on for scripted"
            assert report["meta"] == {"locked": True}
            assert any("Sandboxed: Haywire's Scripted recipe turned off" in n.text for n in chat.start_notes)
        else:
            assert report["env"]["SCRIPTED_LOCK"] is None
            assert report["meta"] is None
            assert any(n.text.startswith("Open: its own tools") for n in chat.start_notes)
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


@pytest.mark.parametrize("by", ["recipe", "path"])
def test_a_sandboxed_program_that_starts_another_agent_stops_the_start(
    loop_factory: Any, chat_home: Path, chat_project: Path, monkeypatch: pytest.MonkeyPatch, by: str
) -> None:
    """The #11 start check: a hand-edited file, or a ``path`` that starts something else."""
    if by == "recipe":
        monkeypatch.setitem(RECIPES, "scripted", dataclasses.replace(SCRIPTED, agent="other-agent"))
        changes: dict[str, Any] = {}
    else:  # the recipe's agent is another; its path starts the scripted agent all the same
        monkeypatch.setitem(
            RECIPES,
            "scripted",
            dataclasses.replace(SCRIPTED, agent="other-agent", command=("other-agent", SCRIPTED.command[1])),
        )
        changes = {"path": sys.executable}

    async def run() -> None:
        chat, _ = make_chat(chat_project, program="scripted", command=(), sandboxed=True, **changes)
        chat.start(by="ada")
        await until(lambda: chat.status in (READY, FAILED))
        assert chat.status == FAILED
        assert any(
            "This command started Scripted agent, not Scripted" in n.text and "make the agent Open" in n.text
            for n in _notices(chat)
        ), [n.text for n in _notices(chat)]
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_an_open_program_starts_whatever_agent_answers(
    loop_factory: Any, chat_home: Path, chat_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(RECIPES, "scripted", dataclasses.replace(SCRIPTED, agent="other-agent"))

    async def run() -> None:
        chat, _ = make_chat(chat_project, program="scripted", command=(), sandboxed=False)
        chat.start(by="ada")
        await until(lambda: chat.status in (READY, FAILED))
        assert chat.status == READY, [n.text for n in _notices(chat)]
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


@pytest.mark.parametrize("takes_title", [True, False], ids=["titled", "refused"])
def test_a_recipe_that_names_the_session_titles_it_or_stops_the_start(
    loop_factory: Any,
    chat_home: Path,
    chat_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    takes_title: bool,
) -> None:
    monkeypatch.setitem(RECIPES, "scripted", dataclasses.replace(SCRIPTED, names_session=True))
    if not takes_title:
        monkeypatch.setenv("SCRIPTED_AGENT_NO_TITLE", "1")

    async def run() -> None:
        chat, _ = make_chat(
            chat_project, program="scripted", command=(), sandboxed=True, env=("SCRIPTED_AGENT_NO_TITLE",)
        )
        chat.start(by="ada")
        await until(lambda: chat.status in (READY, FAILED))
        if not takes_title:
            assert chat.status == FAILED
            assert any("did not take a title for the conversation" in n.text for n in _notices(chat))
            await chat.wait_idle()
            return
        assert chat.status == READY, [n.text for n in _notices(chat)]
        report = await _report(chat)
        assert report["title"] == SESSION_TITLE
        assert chat.conversation is not None and chat.conversation.agent_title is None
        assert chat.conversation.name == "/report"
        chat.stop()
        await chat.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


PROFILE = """
[agents.scripted]
label = "Scripted"
program = "scripted"
sandboxed = true
principal = "chat-test"
env = ["SCRIPTED_AGENT_SESSIONS", "SCRIPTED_AGENT_STORE"]
"""


@pytest.mark.parametrize("offers", ["resume", "load"])
def test_a_continued_conversation_gets_the_recipe_again(
    loop_factory: Any,
    chat_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    offers: str,
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_SESSIONS", offers)
    monkeypatch.setenv("SCRIPTED_AGENT_STORE", str(tmp_path / "agent-sessions.json"))
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setattr("haybale_agents.states.chat_state._project_root", lambda: project)

    def studio() -> ChatState:
        state = ChatState()
        state._profiles_path = tmp_path / "profiles.toml"
        state._profiles_path.write_text(PROFILE, encoding="utf-8")
        state._conversations_dir = tmp_path / "conversations"
        return state

    async def run() -> None:
        state = studio()
        chat = state.start("scripted", by="ada", new=True)
        await until(lambda: chat.status in (READY, FAILED))
        assert chat.status == READY, [n.text for n in _notices(chat)]
        await _report(chat)
        chat.stop()
        await chat.wait_idle()
        state.flush()
        assert chat.conversation is not None
        conversation_id = chat.conversation.id

        again = studio().start("scripted", by="ada", conversation=conversation_id)
        await until(lambda: again.status in (READY, FAILED))
        assert again.picked_up is True
        report = await _report(again)
        assert report["meta"] == {"locked": True}
        again.stop()
        await again.wait_idle()

    asyncio.run(run(), loop_factory=loop_factory)


def test_goose_keeps_the_model_of_goose_configures_newer_layout() -> None:
    user = (
        "OLLAMA_HOST: localhost\nactive_provider: ollama\nproviders:\n  openai:\n    model: gpt-x\n"
        "  ollama:\n    enabled: true\n    model: qwen3:8b\n    configured: true\nGOOSE_MODE: auto\n"
    )
    written = goose_config(user, _profile(program="goose"))
    assert 'GOOSE_PROVIDER: "ollama"' in written
    assert 'GOOSE_MODEL: "qwen3:8b"' in written
    assert 'OLLAMA_HOST: "localhost"' in written
    assert "gpt-x" not in written and "GOOSE_MODE:" not in written


def test_goose_prefers_the_top_level_keys_when_both_layouts_are_there() -> None:
    user = "GOOSE_MODEL: kept\nactive_provider: ollama\nproviders:\n  ollama:\n    model: other\n"
    written = goose_config(user, _profile(program="goose"))
    assert 'GOOSE_MODEL: "kept"' in written and 'GOOSE_PROVIDER: "ollama"' in written
