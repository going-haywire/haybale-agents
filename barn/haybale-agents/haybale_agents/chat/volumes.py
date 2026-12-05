"""Volumes and agents: where a profile can start, and a volume for an agent's own folder.

An agent's own folder is a plain folder of this library's (``profiles.own_folder``),
not a volume. A user who wants it as one adds a volume with that location in the
Volumes editor, by hand or from the agent's menu, which only asks the Volumes editor
to open its *Add a volume* dialog filled in (:func:`folder_volume_request`). Nothing
here makes, changes or removes volumes: the volume is the user's. Nothing links the
two either: the Agents editor finds the volume by its location
(:func:`folder_volume`), so a volume that was moved or deleted is simply no longer
shown with the agent.
"""

from __future__ import annotations

from pathlib import Path

from haybale_agents.chat.profiles import LIBRARY_ID, AgentProfile, own_folder
from haywire.api import VolumeStatus, list_volumes
from haywire.api.workbench import RevealAddVolume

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


def folder_volume_name(name: str) -> str:
    """Return the volume name the menu suggests for agent ``name``'s own folder."""
    return f"agent-{name}"


def folder_volume(profile: AgentProfile) -> VolumeStatus | None:
    """Return a volume whose location is ``profile``'s own folder, if any; the suggested name first."""
    folder = own_folder(profile.name)
    suggested = f"user:volume:{folder_volume_name(profile.name)}"
    found = [s for s in list_volumes() if s.location is not None and _same(s.location, folder)]
    found.sort(key=lambda s: s.key != suggested)
    return found[0] if found else None


def folder_volume_request(profile: AgentProfile) -> RevealAddVolume:
    """Return the request that has the Volumes editor open its Add dialog for ``profile``'s own folder."""
    return RevealAddVolume(
        name=folder_volume_name(profile.name),
        volume_label=f"Agent {profile.label}",
        description=f"The folder the agent {profile.label} starts in",
        location=str(own_folder(profile.name)),
    )


def _same(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return a == b
