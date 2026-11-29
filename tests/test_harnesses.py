"""Find agents: fake harness executables on a PATH of their own; no network, no model, no real CLI."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from chat_support import process_gone, until
from editor_support import backends
from harness_support import Bin, fake_bin
from haybale_agents.chat import harnesses as h
from haybale_agents.chat.profiles import LOCAL_MODEL, PROVIDER_MODEL, check_profile

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

pytest.importorskip("fcntl")  # POSIX only: the fakes are shell scripts

CLAUDE_STATUS = {
    "loggedIn": True,
    "authMethod": "claude.ai",
    "apiProvider": "firstParty",
    "email": "someone@example.com",
    "orgName": "Some Org",
    "orgId": "org-123",
    "planTier": "max",
    "subscriptionType": "max",
}


@pytest.fixture(params=backends())
def anyio_backend(request: pytest.FixtureRequest) -> object:
    return request.param


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bin:
    return fake_bin(tmp_path, monkeypatch)


def harness(hid: str) -> h.Harness:
    return next(x for x in h.HARNESSES if x.id == hid)


async def detect(hid: str, tmp_path: Path, timeout: float = 10.0) -> h.Finding:
    cwd = tmp_path / "cwd"
    cwd.mkdir(exist_ok=True)
    return await h.detect(harness(hid), cwd=str(cwd), timeout=timeout)


def test_the_list_is_the_decided_one_and_adds_no_widening_flags() -> None:
    assert [x.id for x in h.HARNESSES] == [
        "opencode",
        "goose",
        "claude",
        "codex",
        "gemini",
        "cline",
        "fast-agent",
        "copilot",
        "kimi",
        "qwen",
        "cursor",
    ]
    commands = {x.id: x.acp for x in h.HARNESSES}
    assert commands["fast-agent"] == ("fast-agent-acp",)  # the registry's -x is left out
    assert commands["qwen"] == ("qwen", "--acp")  # and --experimental-skills
    assert harness("fast-agent").version is None  # no documented version command: presence only


@pytest.mark.anyio
async def test_a_missing_harness_runs_nothing(fake: Bin, tmp_path: Path) -> None:
    finding = await detect("opencode", tmp_path)
    assert finding.state == h.MISSING
    assert not finding.ready
    assert finding.ran == []


@pytest.mark.anyio
async def test_opencode_found_with_no_login_runs_on_opencodes_hosted_models(
    fake: Bin, tmp_path: Path
) -> None:
    fake.add(
        "opencode",
        '[ "$1" = --version ] && echo "opencode v2.4.2"\n'
        '[ "$1" = auth ] && echo "No authenticated integrations"\nexit 0',
    )
    finding = await detect("opencode", tmp_path)
    assert finding.state == h.FOUND
    assert finding.version == "opencode v2.4.2"
    assert finding.sign_in == h.SignIn(False, "no provider login")
    assert finding.model == h.ModelPlace(PROVIDER_MODEL, "OpenCode Zen (OpenCode's hosted models)")
    assert finding.ready
    assert fake.ran() == ["opencode --version", "opencode auth list"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({"model": "ollama/qwen3:8b"}, h.ModelPlace(LOCAL_MODEL, "Ollama")),
        (
            {
                "model": "lms/qwen3",
                "provider": {"lms": {"options": {"baseURL": "http://127.0.0.1:1234/v1"}}},
            },
            h.ModelPlace(LOCAL_MODEL, "LM Studio (127.0.0.1:1234)"),
        ),
        ({"model": "anthropic/claude-sonnet"}, h.ModelPlace(PROVIDER_MODEL, "Anthropic")),
    ],
)
async def test_opencode_reads_only_its_model_and_that_providers_base_url(
    fake: Bin, tmp_path: Path, config: dict[str, object], expected: h.ModelPlace
) -> None:
    fake.add("opencode", "exit 0")
    folder = Path(os.environ["HOME"]) / ".config" / "opencode"
    folder.mkdir(parents=True)
    (folder / "opencode.json").write_text(json.dumps(config), encoding="utf-8")
    assert (await detect("opencode", tmp_path)).model == expected


@pytest.mark.anyio
async def test_claude_keeps_only_whether_and_how_never_the_account(fake: Bin, tmp_path: Path) -> None:
    fake.add(
        "claude", f"[ \"$1\" = auth ] && {{ echo '{json.dumps(CLAUDE_STATUS)}'; exit 0; }}\necho 2.1.332"
    )
    finding = await detect("claude", tmp_path)
    assert finding.sign_in == h.SignIn(True, "claude.ai subscription", "firstParty")
    assert finding.model == h.ModelPlace(PROVIDER_MODEL, "Anthropic")
    assert "someone@example.com" not in repr(finding)
    assert "Some Org" not in repr(finding)
    assert finding.harness.note == h.CLAUDE_TERMS


@pytest.mark.anyio
async def test_claude_on_bedrock_runs_on_amazons_servers(fake: Bin, tmp_path: Path) -> None:
    status = {**CLAUDE_STATUS, "apiProvider": "bedrock", "authMethod": "api_key"}
    fake.add("claude", f"[ \"$1\" = auth ] && {{ echo '{json.dumps(status)}'; exit 0; }}\necho 2.1.332")
    finding = await detect("claude", tmp_path)
    assert finding.model == h.ModelPlace(PROVIDER_MODEL, "Amazon Bedrock")


@pytest.mark.anyio
async def test_a_harness_without_its_adapter_is_not_ready_and_says_which(fake: Bin, tmp_path: Path) -> None:
    fake.add("codex", '[ "$1" = login ] && { echo "Not logged in"; exit 1; }\necho "codex-cli 0.172.0"')
    finding = await detect("codex", tmp_path)
    assert finding.state == h.FOUND
    assert finding.sign_in == h.SignIn(False)
    assert not finding.ready
    assert "codex-acp" in finding.why_not_ready
    assert "@agentclientprotocol/codex-acp" in finding.why_not_ready
    assert fake.ran() == ["codex --version", "codex login status"]  # the adapter is looked up, never run


@pytest.mark.anyio
async def test_with_its_adapter_codex_is_ready_and_its_profile_runs_the_adapter(
    fake: Bin, tmp_path: Path
) -> None:
    fake.add(
        "codex", '[ "$1" = login ] && { echo "Logged in using ChatGPT"; exit 0; }\necho "codex-cli 0.172.0"'
    )
    fake.add("codex-acp", "exit 0")
    finding = await detect("codex", tmp_path)
    assert finding.sign_in == h.SignIn(True, "ChatGPT account")
    assert finding.ready
    profile = finding.profile(taken={"codex"})
    assert profile.name == "codex-2"
    assert profile.command == ("codex-acp",)
    assert profile.principal == "chat-codex-2"
    assert profile.model_runs == PROVIDER_MODEL
    assert profile.model_by == "OpenAI"
    check_profile(profile)
    assert "codex-acp" not in " ".join(fake.ran())


@pytest.mark.anyio
async def test_codex_on_ollama_runs_on_this_machine(fake: Bin, tmp_path: Path) -> None:
    fake.add("codex", "exit 0")
    folder = Path(os.environ["HOME"]) / ".codex"
    folder.mkdir()
    (folder / "config.toml").write_text(
        'profile = "local"\n[profiles.local]\nmodel_provider = "ollama"\n', encoding="utf-8"
    )
    assert (await detect("codex", tmp_path)).model == h.ModelPlace(LOCAL_MODEL, "Ollama")


@pytest.mark.anyio
async def test_goose_on_ollama_runs_on_this_machine(fake: Bin, tmp_path: Path) -> None:
    fake.add("goose", "echo 1.61.1")
    folder = Path(os.environ["HOME"]) / ".config" / "goose"
    folder.mkdir(parents=True)
    (folder / "config.yaml").write_text("GOOSE_PROVIDER: ollama\nGOOSE_MODEL: qwen3\n", encoding="utf-8")
    finding = await detect("goose", tmp_path)
    assert finding.model == h.ModelPlace(LOCAL_MODEL, "Ollama (localhost:11434)")
    assert finding.sign_in is None  # goose has no login to ask about


@pytest.mark.anyio
async def test_fast_agent_is_found_but_never_run(fake: Bin, tmp_path: Path) -> None:
    fake.add("fast-agent-acp", "exit 0")
    finding = await detect("fast-agent", tmp_path)
    assert finding.state == h.FOUND
    assert finding.ready
    assert fake.ran() == []


@pytest.mark.anyio
async def test_a_slow_harness_is_reported_and_its_whole_group_killed(fake: Bin, tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    fake.add("gemini", f'sleep 30 &\necho $! > "{pidfile}"\nwait')
    finding = await detect("gemini", tmp_path, timeout=0.5)
    assert finding.state == h.SLOW, finding
    assert "no answer within" in finding.reason
    pid = int(pidfile.read_text())
    await until(lambda: process_gone(pid), timeout=5)


@pytest.mark.anyio
async def test_cancelling_the_search_kills_what_runs(fake: Bin, tmp_path: Path) -> None:
    import asyncio

    pidfile = tmp_path / "child.pid"
    fake.add("kimi", f'sleep 30 &\necho $! > "{pidfile}"\nwait')
    task = asyncio.ensure_future(h.find_harnesses(harnesses=[harness("kimi")], timeout=30))
    await until(pidfile.exists, timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pid = int(pidfile.read_text())
    await until(lambda: process_gone(pid), timeout=5)


@pytest.mark.anyio
async def test_an_inactive_mise_shim_is_asked_mise_which_and_never_run(fake: Bin, tmp_path: Path) -> None:
    fake.add("mise", 'echo "mise ERROR qwen is a mise bin however it is not currently active" >&2\nexit 1')
    (fake.folder / "qwen").symlink_to(fake.folder / "mise")
    finding = await detect("qwen", tmp_path)
    assert finding.state == h.NOT_RUN
    assert "may install it" in finding.reason
    assert fake.ran() == ["mise which qwen"]


@pytest.mark.anyio
async def test_an_active_mise_shim_runs_the_real_binary_mise_names(fake: Bin, tmp_path: Path) -> None:
    installs = tmp_path / "installs"
    installs.mkdir()
    real = fake.add("kimi", "echo 2.8.1", folder=installs)
    fake.add("mise", f'[ "$1" = which ] && echo "{real}"')
    (fake.folder / "kimi").symlink_to(fake.folder / "mise")
    finding = await detect("kimi", tmp_path)
    assert finding.state == h.FOUND
    assert finding.version == "2.8.1"
    assert fake.ran() == ["mise which kimi", "kimi --version"]
    assert finding.ran == ["mise which kimi", "kimi --version"]


@pytest.mark.anyio
async def test_aqua_and_npx_wrappers_are_not_run(fake: Bin, tmp_path: Path) -> None:
    fake.add("aqua-proxy", "exit 0")
    (fake.folder / "gemini").symlink_to(fake.folder / "aqua-proxy")
    wrapper = fake.folder / "cline"
    wrapper.write_text("#!/usr/bin/env -S npx -y cline\n", encoding="utf-8")
    wrapper.chmod(0o755)
    gemini = await detect("gemini", tmp_path)
    cline = await detect("cline", tmp_path)
    assert (gemini.state, cline.state) == (h.NOT_RUN, h.NOT_RUN)
    assert "aqua" in gemini.reason
    assert "npx" in cline.reason
    assert fake.ran() == []


@pytest.mark.anyio
async def test_a_relative_path_entry_is_skipped(
    fake: Bin, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rel = tmp_path / "rel"
    rel.mkdir()
    fake.add("goose", "echo 1.0", folder=rel)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "rel")  # and nothing else
    assert (await detect("goose", tmp_path)).state == h.MISSING


@pytest.mark.anyio
async def test_commands_run_in_an_empty_folder_with_the_agents_environment_and_the_guard(
    fake: Bin, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "seen"
    fake.add("copilot", f'pwd > "{out}.pwd"\nls -A > "{out}.ls"\nenv > "{out}.env"\necho 1.0.117')
    monkeypatch.setenv("STUDIO_ONLY_SECRET", "nope")
    monkeypatch.setenv("GH_TOKEN", "gh-test-token")
    monkeypatch.chdir(tmp_path)
    finding = await h.find_harnesses(harnesses=[harness("copilot")], timeout=10)
    env = dict(line.split("=", 1) for line in Path(f"{out}.env").read_text().splitlines() if "=" in line)
    assert env["MISE_OFFLINE"] == "1"
    assert env["MISE_AUTO_INSTALL"] == "0"
    assert "STUDIO_ONLY_SECRET" not in env
    assert env["GH_TOKEN"] == "gh-test-token"  # a key variable the agent will be given
    assert finding[0].keys_set == ("GH_TOKEN",)
    assert finding[0].profile().env == ("GH_TOKEN",)
    assert Path(f"{out}.pwd").read_text().strip() != str(tmp_path)
    assert Path(f"{out}.ls").read_text() == ""
    assert not Path(Path(f"{out}.pwd").read_text().strip()).exists()  # removed afterwards


@pytest.mark.anyio
async def test_output_beyond_the_limit_is_dropped(fake: Bin, tmp_path: Path) -> None:
    fake.add("goose", "head -c 400000 /dev/zero | tr '\\0' x\necho")
    finding = await detect("goose", tmp_path)
    assert finding.state == h.FOUND
    assert len(finding.version) <= 80


@pytest.mark.anyio
async def test_the_search_reports_each_harness_as_it_finishes(fake: Bin, tmp_path: Path) -> None:
    fake.add("goose", "echo 1.61.1")
    seen: list[str] = []
    findings = await h.find_harnesses(lambda f: seen.append(f.harness.id), timeout=10)
    assert sorted(seen) == sorted(x.id for x in h.HARNESSES)
    states = {f.harness.id: f.state for f in findings}
    assert states["goose"] == h.FOUND
    assert {s for k, s in states.items() if k != "goose"} == {h.MISSING}


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://localhost:11434", "Ollama (localhost:11434)"),
        ("127.0.0.1:8080", "llama-server (127.0.0.1:8080)"),
        ("http://[::1]:9000/v1", "a server on this machine (::1:9000)"),
        ("https://api.example.com/v1", None),
        ("http://bad:port", None),
    ],
)
def test_local_servers_are_named_by_their_port(url: str, expected: str | None) -> None:
    assert h.local_server(url) == expected


def test_a_status_answer_that_is_not_plain_text_is_not_shown() -> None:
    status = {"loggedIn": True, "authMethod": "<b>someone@example.com</b>", "apiProvider": "firstParty"}
    sign_in = h._read_claude(h.Ran(0, json.dumps(status)))
    assert sign_in.signed_in is True
    assert sign_in.how == ""
