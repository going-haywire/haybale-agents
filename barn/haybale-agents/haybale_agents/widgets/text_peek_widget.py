"""Text Peek widget — a long read-only text as one line, the whole of it in a dialog."""

from __future__ import annotations

from typing import Any

from nicegui import ui

from haywire.api import BaseWidget, widget
from haywire.api.workbench import hui

EMPTY = "—"
"""What the line shows while the text is empty."""


def preview(text: str) -> str:
    """Return the line the widget shows for ``text``: its words on one line, and its length."""
    words = " ".join(text.split())
    if not words:
        return EMPTY
    return f"{words} · {size(text)}"


def size(text: str) -> str:
    """Return the length of ``text`` in words a person reads at a glance: ``812 chars``, ``3.2k chars``."""
    count = len(text)
    if count < 1000:
        return f"{count} char" + ("" if count == 1 else "s")
    return f"{count / 1000:.1f}k chars"


@widget(description="Shows a long read-only text as one line, and the whole text in a dialog", min_width=120)
class TextPeekWidget(BaseWidget):
    """Shows a long text the node writes, such as a model's reasoning, without taking room.

    The row shows the start of the text on one line, cut with an ellipsis, and its length
    (`3.2k chars`); the node keeps its height however long the text gets. The expand button
    opens the whole text in a dialog, read-only and scrollable, with a Copy button. An empty
    text shows a dimmed `—` and no button. Nothing in it edits the value.

    Options (in `properties`):

    - `title`: the dialog's title (default: `Text`).

    ```python
    thinking = setting[STRING](
        "",
        label="Thinking",
        widget=TextPeekWidget.config(properties={"title": "Thinking"}),
        promotable=Promotable.OUTLET | Promotable.CONFIG,
        store=StoreStrategy.NEVER,
    )
    ```
    """

    def build(self) -> Any:
        with ui.row().classes("w-full flex-nowrap items-center gap-1 min-w-0") as root:
            self._line = ui.label(EMPTY).classes("flex-1 min-w-0 truncate text-xs").mark("text-peek-line")
            self._open = hui.icon_action(hui.icon.expand_full, tooltip="Show all", on_click=self._show)
            self._open.mark("text-peek-open")
        return root

    def on_model_changed(self, value: Any) -> None:
        super().on_model_changed(value)
        text = self._text(value)
        self._line.set_text(preview(text))
        empty = not text.strip()
        if empty:
            self._line.classes(add="hw-text-dim")
        else:
            self._line.classes(remove="hw-text-dim")
        self._open.set_visibility(not empty)

    def _text(self, value: Any) -> str:
        return "" if value is None else str(value)

    def _show(self) -> None:
        """Open the whole text, read-only, in a dialog."""
        text = self._text(self.get_value())
        title = str(self._config.get("properties", {}).get("title") or "Text")
        with ui.dialog() as dialog, hui.dialog_card("w-[640px] max-w-full"):
            ui.label(title).classes("text-sm font-medium")
            with ui.scroll_area().classes("w-full h-[60vh]"):
                ui.label(text).classes("text-xs w-full").style("white-space: pre-wrap;").mark(
                    "text-peek-full"
                )
            with hui.action_row().classes("mt-2"):
                ui.button("Copy", on_click=lambda: ui.clipboard.write(text)).props("flat dense")
                ui.button("Close", on_click=dialog.close).props("flat dense")
        dialog.on("hide", dialog.delete)
        dialog.open()
