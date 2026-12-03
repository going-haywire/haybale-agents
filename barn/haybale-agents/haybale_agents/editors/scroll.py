"""A scroll area that fills what is left of its column, shared by the Agents editor's panes."""

from __future__ import annotations

from nicegui import ui


def filling_scroll_area() -> ui.scroll_area:
    """Return a scroll area that takes the rest of its column, its content as wide as it."""
    return (
        ui.scroll_area()
        .classes("flex-1 w-full min-h-0")
        .props('content-style="width: 100%" content-active-style="width: 100%"')
    )
