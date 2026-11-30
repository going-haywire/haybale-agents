"""Cut streamed text into the chunks Stream LLM sends: pieces, words, lines or sentences."""

from __future__ import annotations

import re

PIECE = "piece"
WORD = "word"
LINE = "line"
SENTENCE = "sentence"
UNITS = (PIECE, WORD, LINE, SENTENCE)
"""``piece`` is as the server sends it, a few characters."""

# A chunk ends after its trailing white space, so the chunks joined are the text.
_ENDS = {
    WORD: re.compile(r"\s+"),
    LINE: re.compile(r"\n+"),
    SENTENCE: re.compile(r"(?:[.!?…]+[\"'”’)\]]*\s+|\n+)"),
}
# A list's number ("1. ", "(a) ") is no sentence: it goes with the sentence after it.
_LIST_MARK = re.compile(r"^\s*(?:\d+|[a-z])[.)]\s+$|^\s*\((?:\d+|[a-z])\)\s+$", re.IGNORECASE)


class Splitter:
    """Collects streamed pieces and hands out whole chunks of one unit.

    ```python
    split = Splitter("sentence")
    split.feed("Hello. How")   # ["Hello. "]
    split.feed(" are you?")    # []
    split.flush()              # "How are you?"
    ```
    """

    def __init__(self, unit: str) -> None:
        if unit not in UNITS:
            raise ValueError(f"unit must be one of {', '.join(UNITS)}")
        self.unit = unit
        self._held = ""

    def feed(self, piece: str) -> list[str]:
        """Take ``piece``; return the chunks it completes, in order."""
        if self.unit == PIECE:
            return [piece] if piece else []
        self._held += piece
        end = start = 0
        chunks: list[str] = []
        for match in _ENDS[self.unit].finditer(self._held):
            if match.end() == len(self._held):
                break  # more white space may follow: the chunk is not complete yet
            if self.unit == SENTENCE and _LIST_MARK.match(self._held[start : match.end()]):
                continue  # keep the number with its sentence
            chunks.append(self._held[start : match.end()])
            start = end = match.end()
        self._held = self._held[end:]
        return [c for c in chunks if c]

    def flush(self) -> str:
        """Return what is held: the end of the text, which no unit's end followed."""
        rest, self._held = self._held, ""
        return rest
