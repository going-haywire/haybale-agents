"""Fake program executables for the Find agents tests: a PATH of their own, nothing real on it."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

import pytest

TOOLS = ("sleep", "env", "ls", "pwd", "head", "tr", "cat")
"""System tools the fakes use, linked one by one, so no real program is ever on ``PATH``."""

KEY_VARIABLES = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "CODEX_API_KEY",
    "COPILOT_GITHUB_TOKEN",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "CURSOR_API_KEY",
    "GOOGLE_API_KEY",
)


class Bin:
    """A folder of fake executables, the only entry of ``PATH``."""

    def __init__(self, folder: Path, log: Path) -> None:
        self.folder = folder
        self.log = log

    def add(self, name: str, body: str, *, folder: Path | None = None) -> Path:
        """Add a ``#!/bin/sh`` script ``name`` that logs its arguments, then runs ``body``."""
        path = (folder or self.folder) / name
        path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n{body}\n', encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return path

    def ran(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []


def fake_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bin:
    """Point ``PATH`` at an empty folder of fakes (and the linked tools), ``HOME`` at an empty one."""
    folder = tmp_path / "bin"
    folder.mkdir()
    tools = tmp_path / "tools"
    tools.mkdir()
    for tool in TOOLS:
        found = shutil.which(tool)
        assert found is not None, tool
        (tools / tool).symlink_to(found)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", os.pathsep.join((str(folder), str(tools))))
    monkeypatch.setenv("HOME", str(home))
    for name in KEY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return Bin(folder, tmp_path / "ran.log")
