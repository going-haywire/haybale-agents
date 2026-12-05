"""The *Features* list of an endpoint's form: one row per feature, Yes, No or unknown.

Detection fills it (``llm.capabilities``); the owner corrects a row with its toggle. A row
the owner changed says so, and a later detection leaves it alone. An agent program's
fixed rows are greyed out: the agent protocol cannot carry them.
"""

from __future__ import annotations

from nicegui import ui

from haybale_agents.llm.capabilities import (
    AGENT_FIXED,
    AGENT_FIXED_WHY,
    FEATURE_KEYS,
    FEATURES,
    Detection,
    merged,
)
from haybale_agents.llm.endpoints import LlmEndpoint
from haywire.api.workbench import hui

YES, NO, UNKNOWN = "yes", "no", "unknown"
CHOICES = {YES: "Yes", NO: "No", UNKNOWN: "?"}
OWNER_HINT = "you set this"
NOTHING_READ = (
    "Nothing read: this server tells nothing about its model. Unknown settings are sent; if the "
    "server refuses one, the node says which."
)


def _choice(value: bool | None) -> str:
    return UNKNOWN if value is None else (YES if value else NO)


class FeaturesBlock:
    """Draws the list into the current container and keeps what the owner set."""

    def __init__(self, endpoint: LlmEndpoint, *, agent: bool, read_again: bool = True) -> None:
        self.agent = agent
        self.values: dict[str, bool] = dict(endpoint.features)
        self.owner: set[str] = set(endpoint.owner)
        self._applying = False
        self._toggles: dict[str, ui.toggle] = {}
        self._marks: dict[str, ui.label] = {}
        with ui.row().classes("w-full items-center no-wrap gap-1 mt-1"):
            hui.section_label("Features")
            self.source = hui.hint("").classes("flex-1 min-w-0 truncate").mark("endpoint-features-source")
            self.again: ui.element | None = None
            if read_again:
                self.again = hui.icon_action(
                    hui.icon.refresh, tooltip="Read the features again (costs no tokens)"
                ).mark("endpoint-features-again")
        with ui.column().classes("w-full gap-0").mark("endpoint-features"):
            for item in FEATURES:
                fixed = agent and item.key in AGENT_FIXED
                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    ui.label(item.label).classes("w-36 text-sm")
                    toggle = (
                        ui.toggle(
                            CHOICES,
                            value=NO if fixed else _choice(self.values.get(item.key)),
                            on_change=lambda e, key=item.key: self._changed(key, e.value),
                        )
                        .props("dense no-caps size=sm")
                        .mark(f"endpoint-feature-{item.key}")
                    )
                    mark = hui.hint(AGENT_FIXED_WHY if fixed else "").mark(
                        f"endpoint-feature-why-{item.key}"
                    )
                    if fixed:
                        toggle.disable()
                    self._toggles[item.key] = toggle
                    self._marks[item.key] = mark
        self._show_marks()

    def detected(self, detection: Detection) -> None:
        """Take what a detection found; the rows the owner set keep their value."""
        self.values = merged(self.values, self.owner, detection)
        self.source.set_text(f"read from {detection.source}" if detection.source else NOTHING_READ)
        self._applying = True
        try:
            for key, toggle in self._toggles.items():
                if not (self.agent and key in AGENT_FIXED):
                    toggle.set_value(_choice(self.values.get(key)))
        finally:
            self._applying = False
        self._show_marks()

    def say(self, text: str) -> None:
        """Show ``text`` where the source goes: a detection running, or why it failed."""
        self.source.set_text(text)

    def result(self) -> tuple[tuple[tuple[str, bool], ...], tuple[str, ...]]:
        """Return the table to save: the values in the editor's order (unknown names kept), and the owner's."""
        fixed = AGENT_FIXED if self.agent else frozenset()
        known = [
            (f.key, self.values[f.key]) for f in FEATURES if f.key in self.values and f.key not in fixed
        ]
        extra = [(k, v) for k, v in self.values.items() if k not in FEATURE_KEYS]
        owner = tuple(f.key for f in FEATURES if f.key in self.owner and f.key not in fixed)
        owner += tuple(k for k in self.owner if k not in FEATURE_KEYS)
        return tuple(known + extra), owner

    def _changed(self, key: str, value: str | None) -> None:
        if self._applying:
            return
        if value in (YES, NO):
            self.values[key] = value == YES
            self.owner.add(key)
        else:
            self.values.pop(key, None)
            self.owner.discard(key)  # back to unknown: the next detection may fill it
        self._show_marks()

    def _show_marks(self) -> None:
        for key, mark in self._marks.items():
            if self.agent and key in AGENT_FIXED:
                continue
            mark.set_text(OWNER_HINT if key in self.owner else "")
