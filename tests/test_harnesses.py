"""The Add dialog's search: fake program executables on a PATH of their own; no network, no model, no real CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chat_support import process_gone, until
from editor_support import backends
from harness_support import Bin, fake_bin
from haybale_agents.chat import harnesses as h
from haybale_agents.chat.profiles import check_profile
from haybale_agents.chat.recipes import RECIPES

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


def test_the_list_is_the_programs_haywire_has_a_recipe_for_with_their_commands() -> None:
    assert [x.id for x in h.HARNESSES] == ["opencode", "claude", "codex", "goose"]
    assert {x.id: x.recipe.command for x in h.HARNESSES} == {
        "opencode": ("opencode", "acp"),
        "claude": ("claude-agent-acp",),
        "codex": ("codex-acp",),
        "goose": ("goose", "acp"),
    }
    assert [x.id for x in h.HARNESSES if x.adapter] == ["claude", "codex"]


def test_the_list_holds_every_recipe_in_its_order() -> None:
    shipped = [recipe for key, recipe in RECIPES.items() if key != "scripted"]  # conftest adds scripted
    assert [x.recipe for x in h.HARNESSES] == shipped


@pytest.mark.anyio
async def test_a_missing_harness_runs_nothing(fake: Bin, tmp_path: Path) -> None:
    finding = await detect("opencode", tmp_path)
    assert finding.state == h.MISSING
    assert not finding.ready
    assert finding.ran == []


@pytest.mark.anyio
async def test_opencode_found_with_no_login_and_checked_with_its_version(fake: Bin, tmp_path: Path) -> None:
    fake.add(
        "opencode",
        '[ "$1" = --version ] && echo "opencode v2.4.2"\n'
        '[ "$1" = auth ] && echo "No authenticated integrations"\nexit 0',
    )
    finding = await detect("opencode", tmp_path)
    assert finding.state == h.FOUND
    assert finding.version == "opencode v2.4.2"
    assert finding.sign_in == h.SignIn(False, "no provider login")
    assert finding.ready and finding.checked  # its recipe names 2.4
    assert fake.ran() == ["opencode --version", "opencode auth list"]


@pytest.mark.anyio
async def test_claude_keeps_only_whether_and_how_never_the_account(fake: Bin, tmp_path: Path) -> None:
    fake.add(
        "claude", f"[ \"$1\" = auth ] && {{ echo '{json.dumps(CLAUDE_STATUS)}'; exit 0; }}\necho 2.1.332"
    )
    finding = await detect("claude", tmp_path)
    assert finding.sign_in == h.SignIn(True, "claude.ai subscription", "firstParty")
    assert "someone@example.com" not in repr(finding)
    assert "Some Org" not in repr(finding)
    assert finding.harness.note == h.CLAUDE_TERMS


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
async def test_with_its_adapter_codex_is_ready_and_its_profile_is_the_program_sandboxed(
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
    assert profile.program == "codex" and profile.sandboxed
    assert profile.argv == ("codex-acp",)
    assert profile.principal == "chat-codex-2"
    check_profile(profile)
    assert "codex-acp" not in " ".join(fake.ran())


def _npm_package(root: Path, package: str, version: str, bin_name: str) -> Path:
    """An npm global install: the package's folder, and a link to its bin in ``root``/bin."""
    folder = root / "lib" / "node_modules" / package
    (folder / "dist").mkdir(parents=True)
    (folder / "package.json").write_text(json.dumps({"name": package, "version": version}), encoding="utf-8")
    script = folder / "dist" / "index.js"
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(0o755)
    return script


@pytest.mark.anyio
async def test_the_adapters_version_is_read_from_its_package_and_compared_with_the_recipe(
    fake: Bin, tmp_path: Path
) -> None:
    fake.add("claude", "echo 2.1.332")
    script = _npm_package(
        tmp_path / "npm", "@agentclientprotocol/claude-agent-acp", "0.113.4", "claude-agent-acp"
    )
    (fake.folder / "claude-agent-acp").symlink_to(script)
    finding = await detect("claude", tmp_path)
    assert finding.ready
    assert finding.version == "2.1.332" and finding.adapter_version == "0.113.4"
    assert finding.checked_version == "0.113.4" and finding.checked  # the recipe names 0.113
    assert "claude-agent-acp" not in " ".join(fake.ran())  # read, never run


@pytest.mark.anyio
async def test_a_version_the_recipe_was_not_checked_with_is_said(fake: Bin, tmp_path: Path) -> None:
    fake.add("goose", "echo 1.62.0")
    finding = await detect("goose", tmp_path)
    assert finding.ready and finding.version == "1.62.0"
    assert not finding.checked


def test_a_package_of_another_name_gives_no_version(tmp_path: Path) -> None:
    script = _npm_package(tmp_path, "something-else", "9.9.9", "x")
    assert h.package_version(str(script), "@agentclientprotocol/codex-acp") == ""
    assert h.package_version(str(tmp_path / "nowhere"), "x") == ""


@pytest.mark.anyio
async def test_goose_has_no_login_to_ask_about(fake: Bin, tmp_path: Path) -> None:
    fake.add("goose", "echo 1.61.1")
    finding = await detect("goose", tmp_path)
    assert finding.sign_in is None
    assert finding.checked
    assert fake.ran() == ["goose --version"]


@pytest.mark.anyio
async def test_a_slow_harness_is_reported_and_its_whole_group_killed(fake: Bin, tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    fake.add("opencode", f'sleep 30 &\necho $! > "{pidfile}"\nwait')
    finding = await detect("opencode", tmp_path, timeout=0.5)
    assert finding.state == h.SLOW, finding
    assert "no answer within" in finding.reason
    pid = int(pidfile.read_text())
    await until(lambda: process_gone(pid), timeout=5)


@pytest.mark.anyio
async def test_cancelling_the_search_kills_what_runs(fake: Bin, tmp_path: Path) -> None:
    import asyncio

    pidfile = tmp_path / "child.pid"
    fake.add("goose", f'sleep 30 &\necho $! > "{pidfile}"\nwait')
    task = asyncio.ensure_future(h.find_harnesses(harnesses=[harness("goose")], timeout=30))
    await until(pidfile.exists, timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pid = int(pidfile.read_text())
    await until(lambda: process_gone(pid), timeout=5)


@pytest.mark.anyio
async def test_cancelling_while_the_command_starts_kills_its_whole_group(
    fake: Bin, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process runs, and has started a child, before the event loop hands it over (#27)."""
    import asyncio

    pidfile = tmp_path / "child.pid"
    fake.add("goose", f'sleep 30 &\necho $! > "{pidfile}"\nwait')
    real_exec = asyncio.create_subprocess_exec

    async def slow_exec(*args: object, **kwargs: object) -> object:
        proc = await real_exec(*args, **kwargs)  # type: ignore[arg-type]
        await until(pidfile.exists, timeout=5)
        await asyncio.sleep(1)  # still "starting" when the search is cancelled
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", slow_exec)
    task = asyncio.ensure_future(h.find_harnesses(harnesses=[harness("goose")], timeout=30))
    await until(pidfile.exists, timeout=5)
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await until(lambda: process_gone(int(pidfile.read_text())), timeout=5)


@pytest.mark.anyio
async def test_an_inactive_mise_shim_is_asked_mise_which_and_never_run(fake: Bin, tmp_path: Path) -> None:
    fake.add("mise", 'echo "mise ERROR goose is a mise bin however it is not currently active" >&2\nexit 1')
    (fake.folder / "goose").symlink_to(fake.folder / "mise")
    finding = await detect("goose", tmp_path)
    assert finding.state == h.NOT_RUN
    assert "may install it" in finding.reason
    assert fake.ran() == ["mise which goose"]


@pytest.mark.anyio
async def test_an_active_mise_shim_runs_the_real_binary_mise_names(fake: Bin, tmp_path: Path) -> None:
    installs = tmp_path / "installs"
    installs.mkdir()
    real = fake.add("goose", "echo 1.61.0", folder=installs)
    fake.add("mise", f'[ "$1" = which ] && echo "{real}"')
    (fake.folder / "goose").symlink_to(fake.folder / "mise")
    finding = await detect("goose", tmp_path)
    assert finding.state == h.FOUND
    assert finding.version == "1.61.0"
    assert fake.ran() == ["mise which goose", "goose --version"]
    assert finding.ran == ["mise which goose", "goose --version"]


@pytest.mark.anyio
async def test_aqua_and_npx_wrappers_are_not_run(fake: Bin, tmp_path: Path) -> None:
    fake.add("aqua-proxy", "exit 0")
    (fake.folder / "goose").symlink_to(fake.folder / "aqua-proxy")
    wrapper = fake.folder / "opencode"
    wrapper.write_text("#!/usr/bin/env -S npx -y opencode-ai\n", encoding="utf-8")
    wrapper.chmod(0o755)
    goose = await detect("goose", tmp_path)
    opencode = await detect("opencode", tmp_path)
    assert (goose.state, opencode.state) == (h.NOT_RUN, h.NOT_RUN)
    assert "aqua" in goose.reason
    assert "npx" in opencode.reason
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
    fake.add("opencode", f'pwd > "{out}.pwd"\nls -A > "{out}.ls"\nenv > "{out}.env"\necho 2.4.3')
    monkeypatch.setenv("STUDIO_ONLY_SECRET", "nope")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test-key")
    monkeypatch.chdir(tmp_path)
    finding = await h.find_harnesses(harnesses=[harness("opencode")], timeout=10)
    env = dict(line.split("=", 1) for line in Path(f"{out}.env").read_text().splitlines() if "=" in line)
    assert env["MISE_OFFLINE"] == "1"
    assert env["MISE_AUTO_INSTALL"] == "0"
    assert "STUDIO_ONLY_SECRET" not in env
    assert env["OPENROUTER_API_KEY"] == "or-test-key"  # a key variable the agent will be given
    assert finding[0].keys_set == ("OPENROUTER_API_KEY",)
    assert finding[0].profile().env == ("OPENROUTER_API_KEY",)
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


def test_a_status_answer_that_is_not_plain_text_is_not_shown() -> None:
    status = {"loggedIn": True, "authMethod": "<b>someone@example.com</b>", "apiProvider": "firstParty"}
    sign_in = h._read_claude(h.Ran(0, json.dumps(status)))
    assert sign_in.signed_in is True
    assert sign_in.how == ""
