"""LLM endpoints in the profiles file: what they hold, the mistakes refused, and the rules shared with agents."""

from __future__ import annotations

from pathlib import Path

import pytest

from haybale_agents.chat.profiles import AgentProfile, ProfileError, load_profiles, save_profile
from haybale_agents.llm.backend import EndpointMissing, LlmError, open_backend
from haybale_agents.llm.endpoints import (
    LlmEndpoint,
    delete_endpoint,
    load_endpoints,
    save_endpoint,
)

LOCAL = LlmEndpoint("qwen-local", "Qwen on Ollama", "http://localhost:11434/v1", "qwen3:8b")


def _file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "profiles.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_an_endpoint_is_read_from_its_table(tmp_path: Path) -> None:
    path = _file(
        tmp_path,
        """
[endpoints.openai]
label = "GPT on OpenAI"
base_url = "https://api.openai.com/v1/"
model = "gpt-5-mini"
key_env = "OPENAI_API_KEY"
timeout_s = 30
""",
    )
    [endpoint] = load_endpoints(path)

    assert endpoint == LlmEndpoint(
        "openai", "GPT on OpenAI", "https://api.openai.com/v1", "gpt-5-mini", "OPENAI_API_KEY", 30.0
    )
    assert not endpoint.local


def test_agents_and_endpoints_live_side_by_side(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_profile(AgentProfile("opencode", "OpenCode", "chat-edit", program="opencode", sandboxed=True), path)
    save_endpoint(LOCAL, path)

    assert [p.name for p in load_profiles(path)] == ["opencode"]
    assert load_endpoints(path) == [LOCAL]
    assert LOCAL.local


def test_saving_keeps_the_admins_comments_and_leaves_defaults_out(tmp_path: Path) -> None:
    path = _file(
        tmp_path,
        "# my endpoints\n[endpoints.qwen-local]  # on the desk\nbase_url = 'http://localhost:1/v1'\nmodel = 'x'\n",
    )
    save_endpoint(LOCAL, path)
    text = path.read_text()

    assert "# my endpoints" in text and "# on the desk" in text
    assert "timeout_s" not in text and "key_env" not in text
    assert load_endpoints(path) == [LOCAL]


def test_new_refuses_a_taken_name(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_endpoint(LOCAL, path, new=True)

    with pytest.raises(ProfileError, match="exists already"):
        save_endpoint(LOCAL, path, new=True)


def test_delete_removes_only_that_endpoint(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_endpoint(LOCAL, path)
    save_endpoint(LlmEndpoint("other", "Other", "http://127.0.0.1:8080/v1", "m"), path)

    assert delete_endpoint("qwen-local", path)
    assert not delete_endpoint("qwen-local", path)
    assert [e.name for e in load_endpoints(path)] == ["other"]


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ("model = 'm'", "'base_url' must be"),
        ("base_url = 'ftp://host/v1'\nmodel = 'm'", "http:// or https://"),
        ("base_url = 'http://localhost/v1?x=1'\nmodel = 'm'", "no query"),
        ("base_url = 'http://localhost/v1'", "'model' must name"),
        ("base_url = 'http://localhost/v1'\nmodel = 'm'\nkey_env = 'not a name'", "'key_env' must be"),
        ("base_url = 'http://localhost/v1'\nmodel = 'm'\ntimeout_s = 0", "'timeout_s' must be"),
        ("base_url = 'http://localhost/v1'\nmodel = 'm'\ntools = true", "unknown keys tools"),
    ],
    ids=["no-url", "scheme", "query", "no-model", "key-name", "timeout", "unknown"],
)
def test_a_wrong_endpoint_is_refused(tmp_path: Path, table: str, message: str) -> None:
    path = _file(tmp_path, f"[endpoints.e]\n{table}\n")

    with pytest.raises(ProfileError, match=message):
        load_endpoints(path)


def test_a_key_never_crosses_the_network_unencrypted(tmp_path: Path) -> None:
    remote = LlmEndpoint("lan", "LAN box", "http://192.168.1.20:11434/v1", "m", key_env="LAN_KEY")
    with pytest.raises(ProfileError, match="unencrypted"):
        save_endpoint(remote, tmp_path / "profiles.toml")

    # Without a key, or to this machine, or over https, it is fine.
    save_endpoint(LlmEndpoint("lan", "LAN box", "http://192.168.1.20:11434/v1", "m"), tmp_path / "a.toml")
    save_endpoint(LlmEndpoint("me", "Me", "http://127.0.0.1:8080/v1", "m", key_env="K"), tmp_path / "b.toml")
    save_endpoint(LlmEndpoint("tls", "TLS", "https://llm.example/v1", "m", key_env="K"), tmp_path / "c.toml")


def test_an_agent_and_an_endpoint_may_not_share_a_name(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_profile(AgentProfile("qwen-local", "Agent", "chat-edit", program="goose", sandboxed=True), path)

    with pytest.raises(ProfileError, match="share a name"):
        save_endpoint(LOCAL, path)
    assert load_endpoints(path) == []  # the file stays as it was


def test_an_agent_never_gets_an_endpoints_key(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_endpoint(
        LlmEndpoint("openai", "OpenAI", "https://api.openai.com/v1", "m", key_env="OPENAI_API_KEY"), path
    )
    leaky = AgentProfile("codex", "Codex", "chat-edit", program="codex", env=("OPENAI_API_KEY", "HOME_X"))

    with pytest.raises(ProfileError, match="passes OPENAI_API_KEY through"):
        save_profile(leaky, path)

    # And the other way round: an endpoint may not take a key an agent passes through.
    save_profile(AgentProfile("codex", "Codex", "chat-edit", program="codex", env=("CODEX_KEY",)), path)
    with pytest.raises(ProfileError, match="passes CODEX_KEY through"):
        save_endpoint(LlmEndpoint("x", "X", "https://x.example/v1", "m", key_env="CODEX_KEY"), path)


def test_a_hand_written_file_that_leaks_a_key_has_an_error(tmp_path: Path) -> None:
    path = _file(
        tmp_path,
        """
[agents.codex]
command = ["codex-acp"]
principal = "chat-edit"
env = ["OPENAI_API_KEY"]

[endpoints.openai]
base_url = "https://api.openai.com/v1"
model = "m"
key_env = "OPENAI_API_KEY"
""",
    )
    with pytest.raises(ProfileError, match="never gets an endpoint's key"):
        load_profiles(path)
    with pytest.raises(ProfileError, match="never gets an endpoint's key"):
        load_endpoints(path)


def test_a_wrong_endpoint_blocks_writing_agents_too(tmp_path: Path) -> None:
    path = _file(tmp_path, "[endpoints.e]\nmodel = 'm'\n")

    with pytest.raises(ProfileError, match="'base_url' must be"):
        save_profile(AgentProfile("a", "A", "chat-edit", command=("x",)), path)


def test_open_backend_resolves_a_name_or_fails(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_endpoint(LOCAL, path)

    assert open_backend("qwen-local", path).identity == ("endpoint", LOCAL.base_url, LOCAL.model)
    with pytest.raises(EndpointMissing, match="no LLM endpoint named 'gpt' on this machine"):
        open_backend("gpt", path)


def test_open_backend_reports_a_broken_file(tmp_path: Path) -> None:
    path = _file(tmp_path, "[endpoints.e\n")

    with pytest.raises(LlmError, match="the profiles file has an error"):
        open_backend("e", path)


# --- agent programs -------------------------------------------------------------------------


def test_an_agent_program_endpoint_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    endpoint = LlmEndpoint(
        "sub", "Claude (Sonnet)", model="sonnet", program="claude", env=("ANTHROPIC_API_KEY",)
    )
    save_endpoint(endpoint, path)

    assert load_endpoints(path) == [endpoint]
    text = path.read_text(encoding="utf-8")
    assert 'program = "claude"' in text and "base_url" not in text
    assert endpoint.is_agent and endpoint.local
    profile = endpoint.agent_profile()
    assert profile.sandboxed and profile.program == "claude" and profile.model == "sonnet"


def test_an_agent_programs_default_model_is_left_out(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_endpoint(LlmEndpoint("sub", "Sub", program="claude"), path)
    assert "model" not in path.read_text(encoding="utf-8")
    assert load_endpoints(path)[0].agent_profile().model is None


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ('program = "nope"', "'program' must be one of"),
        ('program = "claude"\nbase_url = "http://localhost:1/v1"', "unknown keys base_url"),
        ('program = "claude"\nkey_env = "K"', "unknown keys key_env"),
        ('program = "claude"\npath = "relative/bin"', "'path' must be the absolute path"),
        ('program = "codex"\nenv = ["CODEX_CONFIG"]', "sets CODEX_CONFIG itself"),
        (
            'program = "opencode"\nenv = ["OPENCODE_DISABLE_CLAUDE_CODE"]',
            "sets OPENCODE_DISABLE_CLAUDE_CODE",
        ),
    ],
)
def test_an_agent_program_endpoint_is_checked(tmp_path: Path, table: str, message: str) -> None:
    path = tmp_path / "profiles.toml"
    path.write_text(f"[endpoints.sub]\n{table}\n", encoding="utf-8")
    with pytest.raises(ProfileError, match=message):
        load_endpoints(path)


def test_an_agent_program_never_gets_a_servers_key(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    path.write_text(
        '[endpoints.api]\nbase_url = "https://api.example.com/v1"\nmodel = "m"\nkey_env = "API_KEY"\n\n'
        '[endpoints.sub]\nprogram = "claude"\nenv = ["API_KEY"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ProfileError, match="passes API_KEY through, the key of the LLM endpoint 'api'"):
        load_endpoints(path)
