"""Volumes and agents: where a profile can start.

An agent's own folder is a plain folder of this library's (``profiles.own_folder``),
not a volume. A user who wants it as one adds a volume with that location in the
Volumes editor; nothing here makes, changes or removes volumes.
"""

from __future__ import annotations

from haybale_agents.chat.profiles import LIBRARY_ID
from haywire.api import list_volumes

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
