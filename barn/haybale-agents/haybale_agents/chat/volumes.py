"""The volumes an agent profile can start in, for the Agents editor's picker."""

from __future__ import annotations

from haybale_agents.chat.profiles import LIBRARY_ID
from haywire.api import list_volumes

OWN = ""
"""The picker's value for the profile's own volume, ``haybale-agents:volume:<name>``."""


def volume_choices(current: str | None = None) -> dict[str, str]:
    """Return the volumes a profile can start in, as key to label; its own volume comes first.

    Other profiles' own volumes are left out. ``current``, the profile's volume now,
    is kept even when this machine does not define it, so editing a profile never
    changes its volume unasked.
    """
    choices = {OWN: "Its own volume"}
    for status in list_volumes():
        if status.owner != LIBRARY_ID:
            choices[status.key] = f"{status.label} ({status.key})"
    if current and current not in choices:
        choices[current] = f"{current} (not defined here)"
    return choices
