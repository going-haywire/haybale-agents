"""Fixtures for this repo's own suite."""

from collections.abc import Iterator
from pathlib import Path

import pytest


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
