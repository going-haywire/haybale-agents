"""The Schema's parsing, the instructions, and reading an answer as data."""

from __future__ import annotations

import pytest

from haybale_agents.llm.structured import SchemaInvalid, answer_data, parse_schema, with_instructions

SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


def test_an_empty_schema_is_none() -> None:
    assert parse_schema("") is None and parse_schema("  \n") is None and parse_schema(None) is None


def test_a_schema_without_a_type_is_taken_as_an_object() -> None:
    assert parse_schema('{"properties": {}}') == {"properties": {}}


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("{", "Schema: not JSON"),
        ("[1]", "Schema: not a JSON schema"),
        ('{"type": "string"}', "Schema: the answer must be an object"),
        ('{"type": "object", "required": 3}', "Schema: not a valid JSON schema"),
    ],
)
def test_a_schema_that_is_not_one_says_why(text: str, says: str) -> None:
    with pytest.raises(SchemaInvalid, match=f"^{says}"):
        parse_schema(text)


def test_the_instructions_follow_the_system() -> None:
    assert with_instructions("", SCHEMA).startswith("Answer with a single JSON object")
    assert with_instructions("Be kind ", SCHEMA).startswith("Be kind\n\nAnswer with")


@pytest.mark.parametrize(
    "text",
    [
        '{"n": 1}',
        'Sure:\n```json\n{"n": 1}\n```\nAnything else?',
        '```\n{"n": 1}\n```',
        'The result is {"n": 1}.',
    ],
)
def test_an_answer_is_read_where_a_model_puts_it(text: str) -> None:
    assert answer_data(text, SCHEMA) == ({"n": 1}, None)


def test_a_misfit_says_where() -> None:
    data, why = answer_data('{"n": "one"}', SCHEMA)
    assert (
        data == {}
        and why == "Data is empty: the answer does not fit the Schema at n: 'one' is not of type 'integer'"
    )
    assert (
        answer_data("{}", SCHEMA)[1]
        == "Data is empty: the answer does not fit the Schema: 'n' is a required property"
    )


def test_a_list_is_not_an_object() -> None:
    assert answer_data("[1, 2]", SCHEMA) == ({}, "Data is empty: the answer is not a JSON object")
