"""Fixtures for this repo's own suite."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from chat_support import SCRIPTED_RECIPE
from haybale_agents.chat.recipes import RECIPES
from haybale_agents.chat.session import Chat


@pytest.fixture(autouse=True)
def scripted_recipe(monkeypatch: pytest.MonkeyPatch) -> object:
    """The scripted agent's recipe, registered for every test: ``program = "scripted"``."""
    monkeypatch.setitem(RECIPES, "scripted", SCRIPTED_RECIPE)
    return SCRIPTED_RECIPE


@pytest.fixture(autouse=True)
def kept_programs() -> Iterator[None]:
    """Every test ends with no agent program kept open for the LLM nodes (``llm.agent_program``)."""
    from haybale_agents.llm.agent_program import PROGRAMS

    yield
    PROGRAMS.close_all()


IDLE_TIMEOUT_S = 30.0
"""How long a test waits for a chat to go idle before it fails naming the tasks left (#27)."""


@pytest.fixture(autouse=True)
def chat_idle_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """``Chat.wait_idle()`` with no timeout gets :data:`IDLE_TIMEOUT_S`, short of the test's own."""
    real = Chat.wait_idle

    async def wait_idle(self: Chat, timeout: float | None = IDLE_TIMEOUT_S) -> None:
        await real(self, timeout)

    monkeypatch.setattr(Chat, "wait_idle", wait_idle)


@pytest.fixture(scope="session")
def project_root() -> Path:
    """The repo root (the directory holding ``barn/``)."""
    return Path(__file__).parent.parent


@pytest.fixture(scope="session")
def library_system(project_root: Path) -> Iterator[object]:
    """A fully initialised library system with this repo's library loaded."""
    from haywire.core.di.config import set_global_injector, set_library_system
    from haywire.core.di.test_config import create_test_library_system

    service = create_test_library_system(
        workspace_root=str(project_root),
        library_paths=[str(project_root / "barn")],
        load_libraries=True,
        enable_file_watching=False,
    )
    set_library_system(service)
    set_global_injector(service.injector)

    yield service

    lib_registry = service.get_library_registry()
    if hasattr(lib_registry, "stop_file_watching"):
        lib_registry.stop_file_watching()
    set_library_system(None)
    set_global_injector(None)


@pytest.fixture
def chat_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A home folder of its own: the library's storage, its volumes file and the agent's HOME."""
    from haywire.core.volumes.store import VolumeStore, set_volume_store

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for name in ("XDG_CONFIG_HOME", "CODEX_HOME", "APPDATA"):  # the programs' settings: in this home
        monkeypatch.delenv(name, raising=False)
    set_volume_store(VolumeStore(home / ".haywire" / "volumes.toml"))
    yield home
    set_volume_store(None)


@pytest.fixture
def chat_project(tmp_path: Path) -> Path:
    """A project folder for the bridge's ``--project``."""
    root = tmp_path / "project"
    root.mkdir()
    return root


def _loop_factories() -> list[object]:
    """The event loops the chat must work on: asyncio's, and uvloop, which the studio runs on."""
    params: list[object] = [pytest.param(None, id="asyncio")]
    try:
        import uvloop
    except ImportError:
        params.append(pytest.param(None, id="uvloop", marks=pytest.mark.skip(reason="no uvloop here")))
    else:
        params.append(pytest.param(uvloop.new_event_loop, id="uvloop"))
    return params


@pytest.fixture(params=_loop_factories())
def loop_factory(request: pytest.FixtureRequest) -> object:
    """Pass as ``asyncio.run(main(), loop_factory=loop_factory)``."""
    return request.param


@pytest.fixture
def roster() -> Iterator[object]:
    """Authentication on, with users and agent principals of every tier.

    Users ``ada`` (admin), ``eve`` (edit), ``otto`` (operate), ``vic`` (view); agent
    principals ``chat-admin``, ``chat-edit`` and ``chat-view``. Tests change
    ``roster.agents`` or ``roster.users`` to demote someone.
    """
    from chat_support import FakeRoster

    from haywire.core.access import access_provider, set_access_provider

    before = access_provider()
    fake = FakeRoster(
        users={"ada": "admin", "eve": "edit", "otto": "operate", "vic": "view"},
        agents={"chat-admin": "admin", "chat-edit": "edit", "chat-view": "view"},
    )
    set_access_provider(fake)  # type: ignore[arg-type]
    yield fake
    set_access_provider(before)


@pytest.fixture
def fake_openai() -> Iterator[object]:
    """A fake OpenAI-compatible server on loopback (``llm_support.FakeOpenAI``)."""
    from llm_support import FakeOpenAI

    server = FakeOpenAI().start()
    yield server
    server.stop()
