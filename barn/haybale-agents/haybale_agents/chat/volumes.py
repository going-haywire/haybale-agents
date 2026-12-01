"""Volumes and agents: where a profile can start, and a volume for an agent's own folder.

An agent's own folder is a plain folder of this library's (``profiles.own_folder``),
not a volume. An admin who wants it as one (to see or move it in the Volumes editor,
or to point something else at it) makes it a *user* volume, ``user:volume:agent-<name>``
(:func:`make_folder_volume`). From then on it is the user's: they move, rename or
delete it in the Volumes editor, and nothing here changes or removes it. Nothing links
the two either: the Agents editor finds the volume by its location, so a volume that
was moved or deleted is simply no longer shown with the agent.
"""

from __future__ import annotations

from pathlib import Path

from haybale_agents.chat.profiles import LIBRARY_ID, AgentProfile, own_folder
from haywire.api import VolumeStatus, ensure_volume, list_volumes

OWN = ""
"""The picker's value for the profile's own folder."""


def volume_choices(current: str | None = None) -> dict[str, str]:
    """Return where a profile can start, as key to label; its own folder comes first.

    The volumes earlier versions made for agents' own folders are left out.
    ``current``, the profile's volume now, is kept even when this machine does not
    define it, so editing a profile never changes its volume unasked.
    """
    choices = {OWN: "Its own folder"}
    for status in list_volumes():
        if status.owner != LIBRARY_ID:
            choices[status.key] = f"{status.label} ({status.key})"
    if current and current not in choices:
        choices[current] = f"{current} (not defined here)"
    return choices


def folder_volume_key(name: str) -> str:
    """Return the key of the user volume :func:`make_folder_volume` makes for agent ``name``."""
    return f"user:volume:agent-{name}"


def folder_volume(profile: AgentProfile) -> VolumeStatus | None:
    """Return a volume whose location is ``profile``'s own folder, if any; its own key first."""
    folder = own_folder(profile.name)
    found = [s for s in list_volumes() if s.location is not None and _same(s.location, folder)]
    found.sort(key=lambda s: s.key != folder_volume_key(profile.name))
    return found[0] if found else None


def make_folder_volume(profile: AgentProfile) -> str:
    """Make ``profile``'s own folder a user volume, and the folder if it is missing; return its key.

    Raises:
        ValueError: If a volume of that key exists already (it may point elsewhere).
        OSError: If the folder cannot be made.
    """
    key = folder_volume_key(profile.name)
    if any(s.key == key for s in list_volumes()):
        raise ValueError(f"A volume {key} exists already; the Volumes editor shows where it points.")
    folder = own_folder(profile.name)
    folder.mkdir(parents=True, exist_ok=True)
    ensure_volume(
        key,
        label=f"Agent {profile.label}",
        description=f"The folder the agent {profile.label} starts in (made from the Agents editor)",
        location=folder,
    )
    return key


def _same(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return a == b
