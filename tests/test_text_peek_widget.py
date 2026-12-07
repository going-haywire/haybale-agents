"""Text Peek: the one line it shows for a long text."""

from __future__ import annotations

import pytest

from haybale_agents.widgets.text_peek_widget import EMPTY, TextPeekWidget, preview, size


def test_a_text_shows_on_one_line_with_its_length() -> None:
    assert preview("First thought.\n\n  Second   thought.") == "First thought. Second thought. · 35 chars"


@pytest.mark.parametrize("text", ["", "  \n\t "])
def test_an_empty_text_shows_a_dash(text: str) -> None:
    assert preview(text) == EMPTY


@pytest.mark.parametrize(("count", "shown"), [(1, "1 char"), (999, "999 chars"), (3240, "3.2k chars")])
def test_the_length_reads_at_a_glance(count: int, shown: str) -> None:
    assert size("x" * count) == shown


def test_it_is_registered_as_a_library_widget(library_system: object) -> None:
    assert TextPeekWidget.class_identity.registry_key == "haybale-agents:widget:TextPeekWidget"
