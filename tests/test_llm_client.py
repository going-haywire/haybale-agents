"""The LLM endpoint client against a fake OpenAI-compatible server: answers, errors, timeout, cancel."""

from __future__ import annotations

import socket
import threading
import time
from typing import Any

import pytest
from llm_support import Reply

from haybale_agents.llm.backend import Cancelled, LlmError, TextRequest, Turn
from haybale_agents.llm.client import HttpEndpointBackend
from haybale_agents.llm.endpoints import LlmEndpoint


def _backend(server: Any, *, key_env: str | None = None, timeout_s: float = 5.0, env: Any = None) -> Any:
    endpoint = LlmEndpoint(
        name="fake",
        label="Fake",
        base_url=server.base_url,
        model="fake-model",
        key_env=key_env,
        timeout_s=timeout_s,
    )
    return HttpEndpointBackend(endpoint, environ=env if env is not None else {})


def test_a_streamed_answer_arrives_piece_by_piece(fake_openai: Any) -> None:
    fake_openai.reply = ["Hel", "lo, ", "world."]
    pieces: list[str] = []

    result = _backend(fake_openai).complete(TextRequest("Say hello"), on_text=pieces.append)

    assert pieces == ["Hel", "lo, ", "world."]
    assert result.text == "Hello, world."
    assert result.finish_reason == "stop"
    assert not result.cut_off


def test_the_request_is_an_openai_chat_completion(fake_openai: Any) -> None:
    _backend(fake_openai).complete(TextRequest("Hi", system="Be brief", temperature=0.2, max_tokens=50))

    request = fake_openai.requests[-1]
    assert request["path"] == "/v1/chat/completions"
    assert request["body"] == {
        "model": "fake-model",
        "messages": [{"role": "system", "content": "Be brief"}, {"role": "user", "content": "Hi"}],
        "stream": True,
        "temperature": 0.2,
        "max_tokens": 50,
        "stream_options": {"include_usage": True},
    }
    assert "Authorization" not in request["headers"]


def test_earlier_turns_go_between_system_and_prompt(fake_openai: Any) -> None:
    history = (Turn("Who?", "Me."), Turn("This", "A cat.", image=True))

    _backend(fake_openai).complete(TextRequest("And now?", system="Be brief", history=history))

    assert fake_openai.requests[-1]["body"]["messages"] == [
        {"role": "system", "content": "Be brief"},
        {"role": "user", "content": "Who?"},
        {"role": "assistant", "content": "Me."},
        {"role": "user", "content": "This\n[image]"},
        {"role": "assistant", "content": "A cat."},
        {"role": "user", "content": "And now?"},
    ]


def test_server_defaults_are_left_alone(fake_openai: Any) -> None:
    _backend(fake_openai).complete(TextRequest("Hi"))

    body = fake_openai.requests[-1]["body"]
    for name in ("temperature", "top_p", "max_tokens", "seed", "stop", "reasoning_effort"):
        assert name not in body
    assert [m["role"] for m in body["messages"]] == ["user"]


def test_the_key_comes_from_the_named_variable(fake_openai: Any) -> None:
    _backend(fake_openai, key_env="FAKE_KEY", env={"FAKE_KEY": "sk-test"}).complete(TextRequest("Hi"))

    assert fake_openai.requests[-1]["headers"]["Authorization"] == "Bearer sk-test"


def test_a_missing_key_fails_before_any_request(fake_openai: Any) -> None:
    with pytest.raises(LlmError, match="FAKE_KEY is not set in the studio's environment"):
        _backend(fake_openai, key_env="FAKE_KEY").complete(TextRequest("Hi"))
    assert fake_openai.requests == []


def test_a_server_that_does_not_stream_answers_in_one_piece(fake_openai: Any) -> None:
    fake_openai.reply = Reply(pieces=["All ", "at once."], stream=False)
    pieces: list[str] = []

    result = _backend(fake_openai).complete(TextRequest("Hi"), on_text=pieces.append)

    assert pieces == ["All at once."]
    assert result.text == "All at once."


def test_an_answer_cut_off_at_the_token_limit_says_so(fake_openai: Any) -> None:
    fake_openai.reply = Reply(pieces=["Once upon"], finish_reason="length")

    result = _backend(fake_openai).complete(TextRequest("Tell a story", max_tokens=2))

    assert result.cut_off


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (
            401,
            {"error": {"message": "Incorrect API key provided", "type": "auth"}},
            "HTTP 401.*Incorrect API key",
        ),
        (404, {"error": "model 'qwen9' not found"}, "HTTP 404.*model 'qwen9' not found"),
        (500, "upstream exploded\nmore", "HTTP 500.*upstream exploded"),
        (422, {"detail": "messages: field required"}, "HTTP 422.*messages: field required"),
    ],
    ids=["openai-error", "ollama-error", "plain-text", "fastapi-detail"],
)
def test_an_http_error_carries_the_servers_reason(
    fake_openai: Any, status: int, body: Any, expected: str
) -> None:
    fake_openai.reply = Reply(status=status, body=body)

    with pytest.raises(LlmError, match=expected):
        _backend(fake_openai).complete(TextRequest("Hi"))


def test_a_model_error_inside_the_stream_is_an_error(fake_openai: Any) -> None:
    fake_openai.reply = Reply(pieces=["Half"], error_mid_stream={"message": "out of memory"})

    with pytest.raises(LlmError, match="the model reports an error: out of memory"):
        _backend(fake_openai).complete(TextRequest("Hi"))


def test_an_answer_without_choices_is_an_error(fake_openai: Any) -> None:
    fake_openai.reply = Reply(status=200, body={"object": "chat.completion"})

    with pytest.raises(LlmError, match="has no choices"):
        _backend(fake_openai).complete(TextRequest("Hi"))


def test_a_server_that_is_not_running_is_named(fake_openai: Any) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    endpoint = LlmEndpoint("gone", "Gone", f"http://127.0.0.1:{port}/v1", "m", timeout_s=2)

    with pytest.raises(LlmError, match="connection refused \\(is the server running\\?\\)"):
        HttpEndpointBackend(endpoint, environ={}).complete(TextRequest("Hi"))


def test_no_new_text_within_the_timeout_fails(fake_openai: Any) -> None:
    fake_openai.reply = Reply(pieces=["slow"], delay_s=10)
    started = time.monotonic()

    with pytest.raises(LlmError, match="no answer from .* within 0.5 s"):
        _backend(fake_openai, timeout_s=0.5).complete(TextRequest("Hi"))
    assert time.monotonic() - started < 5


def test_a_slow_answer_that_keeps_coming_is_not_cut_off(fake_openai: Any) -> None:
    fake_openai.reply = Reply(pieces=["a", "b", "c", "d"], delay_s=0.3)

    result = _backend(fake_openai, timeout_s=0.6).complete(TextRequest("Hi"))

    assert result.text == "abcd"  # 1.2 s in all, but never 0.6 s without new text


def test_cancel_ends_a_call_within_a_second(fake_openai: Any) -> None:
    fake_openai.reply = Reply(pieces=["first", "never"], delay_s=0.2)
    cancel = threading.Event()
    pieces: list[str] = []

    def on_text(piece: str) -> None:
        pieces.append(piece)
        fake_openai.reply.delay_s = 30  # the next piece would take long
        cancel.set()

    started = time.monotonic()
    with pytest.raises(Cancelled):
        _backend(fake_openai, timeout_s=60).complete(TextRequest("Hi"), cancel=cancel, on_text=on_text)

    assert pieces == ["first"]
    assert time.monotonic() - started < 2


def test_list_models_reads_the_servers_list(fake_openai: Any) -> None:
    assert _backend(fake_openai).list_models() == ["fake-model", "other-model"]
    assert fake_openai.requests[-1]["path"] == "/v1/models"


def test_list_models_carries_an_error(fake_openai: Any) -> None:
    fake_openai.reply = Reply(status=403, body={"error": {"message": "forbidden"}})

    with pytest.raises(LlmError, match="HTTP 403.*forbidden"):
        _backend(fake_openai).list_models()


def test_the_small_settings_reach_the_server(fake_openai: Any) -> None:
    request = TextRequest("Hi", top_p=0.9, seed=7, stop=("###", "END"), reasoning_effort="low")

    _backend(fake_openai).complete(request)

    body = fake_openai.requests[-1]["body"]
    assert body["top_p"] == 0.9
    assert body["seed"] == 7
    assert body["stop"] == ["###", "END"]
    assert body["reasoning_effort"] == "low"


_USAGE = {
    "prompt_tokens": 12,
    "completion_tokens": 80,
    "total_tokens": 92,
    "completion_tokens_details": {"reasoning_tokens": 40},
}


def test_a_stream_gives_the_token_counts_of_its_last_chunk(fake_openai: Any) -> None:
    fake_openai.reply = Reply(pieces=["Hello"], usage=_USAGE)

    result = _backend(fake_openai).complete(TextRequest("Hi"))

    assert result.text == "Hello"
    assert result.usage == {"prompt": 12, "completion": 80, "total": 92, "reasoning": 40}


def test_a_whole_answer_gives_its_token_counts(fake_openai: Any) -> None:
    fake_openai.reply = Reply(pieces=["Hello"], stream=False, usage={"prompt_tokens": 3, "total_tokens": 5})

    result = _backend(fake_openai).complete(TextRequest("Hi"))

    assert result.usage == {"prompt": 3, "total": 5}


def test_no_counts_from_the_server_give_none(fake_openai: Any) -> None:
    result = _backend(fake_openai).complete(TextRequest("Hi"))

    assert result.usage == {}


def test_a_server_that_refuses_the_usage_option_is_asked_again_without_it(fake_openai: Any) -> None:
    fake_openai.refuse = {"stream_options"}
    fake_openai.reply = Reply(pieces=["Hello"])

    result = _backend(fake_openai).complete(TextRequest("Hi"))

    assert result.text == "Hello"
    asked = [r["body"] for r in fake_openai.requests if r["method"] == "POST"]
    assert ["stream_options" in body for body in asked] == [True, False]


def test_another_refusal_is_not_asked_again(fake_openai: Any) -> None:
    fake_openai.refuse = {"seed"}

    with pytest.raises(LlmError, match="seed"):
        _backend(fake_openai).complete(TextRequest("Hi", seed=1))

    assert len([r for r in fake_openai.requests if r["method"] == "POST"]) == 1


@pytest.mark.parametrize("key", ["reasoning_content", "reasoning"])
@pytest.mark.parametrize("stream", [True, False])
def test_the_reasoning_is_kept_apart_from_the_answer(fake_openai: Any, key: str, stream: bool) -> None:
    fake_openai.reply = Reply(
        pieces=["42"], thinking=["Six ", "times seven."], thinking_key=key, stream=stream
    )
    pieces: list[str] = []

    result = _backend(fake_openai).complete(TextRequest("Hi"), on_text=pieces.append)

    assert result.text == "42"
    assert "".join(pieces) == "42"
    assert result.thinking == "Six times seven."
