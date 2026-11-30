"""Stream LLM's chunks: pieces, words, lines and sentences, which joined are the whole text."""

from __future__ import annotations

import pytest

from haybale_agents.llm.split import Splitter

PIECES = ["Hel", "lo there. How ", "are you?", " Fine!\nNe", "xt line", " e.g. 3.14 is pi."]


def _chunks(unit: str, pieces: list[str] = PIECES) -> list[str]:
    split = Splitter(unit)
    chunks = [chunk for piece in pieces for chunk in split.feed(piece)]
    rest = split.flush()
    return chunks + ([rest] if rest else [])


@pytest.mark.parametrize("unit", ["piece", "word", "line", "sentence"])
def test_the_chunks_joined_are_the_text(unit: str) -> None:
    assert "".join(_chunks(unit)) == "".join(PIECES)


def test_pieces_go_out_as_they_came() -> None:
    assert _chunks("piece") == PIECES


def test_sentences() -> None:
    assert _chunks("sentence") == [
        "Hello there. ",
        "How are you? ",
        "Fine!\n",
        "Next line e.g. ",
        "3.14 is pi.",
    ]


def test_lines() -> None:
    assert _chunks("line") == ["Hello there. How are you? Fine!\n", "Next line e.g. 3.14 is pi."]


def test_words_keep_their_space() -> None:
    assert _chunks("word", ["one tw", "o  three"]) == ["one ", "two  ", "three"]


def test_a_chunk_waits_while_its_white_space_may_go_on() -> None:
    split = Splitter("sentence")
    assert split.feed("Done.") == []
    assert split.feed(" ") == []  # a newline may still follow
    assert split.feed("Next") == ["Done. "]


def test_an_unknown_unit_is_refused() -> None:
    with pytest.raises(ValueError, match="unit must be one of"):
        Splitter("paragraph")


def test_a_lists_number_stays_with_its_sentence() -> None:
    pieces = ["1. Red is warm.  \n2", ". Blue is cool. a) one. (b) two."]
    assert _chunks("sentence", pieces) == [
        "1. Red is warm.  \n",
        "2. Blue is cool. ",
        "a) one. ",
        "(b) two.",
    ]
