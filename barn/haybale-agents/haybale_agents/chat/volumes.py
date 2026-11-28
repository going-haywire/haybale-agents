"""The volumes an agent profile can start in, for the Agents editor's picker."""

from __future__ import annotations

import haywire.api
from haybale_agents.chat.profiles import LIBRARY_ID, PROJECT_VOLUME

OWN = ""
"""The picker's value for the profile's own volume, ``haybale-agents:volume:<name>``."""


def volume_choices(current: str | None = None) -> dict[str, str]:
    """Return the volumes a profile can start in, as key to label; its own volume comes first.

    Other profiles' own volumes are left out. ``current``, the profile's volume now,
    is kept even when this machine does not define it, so editing a profile never
    changes its volume unasked.
    """
    choices = {OWN: "Its own volume"}
    # list_volumes reaches haywire.api with haywire-core 0.6.8 (going-haywire/haywire, C2).
    lister = getattr(haywire.api, "list_volumes", None)
    if lister is not None:
        for status in lister():
            if not status.key.startswith(f"{LIBRARY_ID}:volume:"):
                choices[status.key] = f"{status.label} ({status.key})"
    else:
        choices[PROJECT_VOLUME] = f"The project ({PROJECT_VOLUME})"
    if current and current not in choices:
        choices[current] = f"{current} (not defined here)"
    return choices
