"""The ⋮ menu at the end of a row: an agent's, a conversation's, or the chat's header."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from nicegui import ui

from haywire.api.workbench import hui


@contextmanager
def row_menu(mark: str) -> Iterator[ui.menu]:
    """Draw the ⋮ button marked ``mark`` and enter its menu.

    A ``hui.menu_row`` drawn inside closes the menu after its command, as in core's
    menus. The click does not reach the row beneath, which may be clickable itself.
    """
    with (
        ui.button(icon="more_vert")
        .props("flat round dense size=sm")
        .classes("shrink-0")
        .on("click.stop", lambda _e: None)
        .tooltip("More actions")
        .mark(mark)
    ):
        menu = hui.menu()
        with menu, hui.open_flyout_group(dismiss=_closer(menu)):
            yield menu


def _closer(menu: ui.menu) -> Callable[[], None]:
    def close() -> None:
        # A command may redraw the row, which deletes the menu first.
        if not menu.is_deleted:
            menu.close()

    return close
