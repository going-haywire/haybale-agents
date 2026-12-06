"""Structured output: an answer that fits a JSON schema, given out as a ``dict``.

Ask LLM's *Schema* setting holds a JSON schema of an object. An endpoint that supports
structured output (``structured_output`` in its feature table, ``llm.capabilities``) gets
it as ``response_format`` and the server keeps the answer to it. One that does not, an
agent program among them, gets it in the instructions instead (:func:`with_instructions`).
Either way the node reads the answer (:func:`answer_data`) and checks it against the
schema: an answer that does not fit gives an empty ``dict`` and a warning on the card,
never an error, so the call still counts.
"""

from __future__ import annotations

import json
import re
from typing import Any

from jsonschema import validators
from jsonschema.exceptions import SchemaError
from jsonschema.exceptions import best_match

_FENCE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


class SchemaInvalid(ValueError):
    """The *Schema* setting is not a JSON schema of an object; the message says why."""


def parse_schema(text: str | None) -> dict[str, Any] | None:
    """Return the schema the *Schema* setting holds, or ``None`` when it is empty.

    Raises:
        SchemaInvalid: It is not JSON, not a valid JSON schema, or not one of an object.
    """
    if text is None or not str(text).strip():
        return None
    try:
        schema = json.loads(text)
    except ValueError as exc:
        raise SchemaInvalid(f"Schema: not JSON ({exc})") from None
    if not isinstance(schema, dict):
        raise SchemaInvalid("Schema: not a JSON schema (it must be a JSON object)")
    if schema.get("type", "object") != "object":
        raise SchemaInvalid(
            f'Schema: the answer must be an object, so its top-level "type" is "object", not {schema["type"]!r}'
        )
    try:
        validators.validator_for(schema).check_schema(schema)
    except SchemaError as exc:
        raise SchemaInvalid(f"Schema: not a valid JSON schema ({exc.message})") from None
    return schema


def with_instructions(system: str, schema: dict[str, Any]) -> str:
    """Return ``system`` followed by the request to answer with JSON that fits ``schema``."""
    ask = (
        "Answer with a single JSON object that fits this JSON schema, and nothing else: "
        "no explanation and no code fence.\n\n" + json.dumps(schema, indent=2)
    )
    return f"{system.rstrip()}\n\n{ask}" if system.strip() else ask


def answer_data(text: str, schema: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Return the object ``text`` holds and ``None``, or ``{}`` and why it does not fit ``schema``.

    Reads the whole text, else a fenced code block, else the text from its first ``{`` to
    its last ``}``: a model asked in the prompt often wraps its JSON.
    """
    data = _object_in(text)
    if data is None:
        return {}, "Data is empty: the answer is not a JSON object"
    error = best_match(validators.validator_for(schema)(schema).iter_errors(data))
    if error is not None:
        where = "/".join(str(part) for part in error.absolute_path)
        at = f" at {where}" if where else ""
        return {}, f"Data is empty: the answer does not fit the Schema{at}: {error.message}"
    return data, None


def _object_in(text: str) -> dict[str, Any] | None:
    candidates = [text]
    candidates += [m.group(1) for m in _FENCE.finditer(text)]
    first, last = text.find("{"), text.rfind("}")
    if 0 <= first < last:
        candidates.append(text[first : last + 1])
    for candidate in candidates:
        try:
            found = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(found, dict):
            return found
    return None
