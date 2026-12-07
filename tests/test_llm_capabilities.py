"""What an LLM endpoint supports: the feature table in the file, its detection, and the node's check."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm import capabilities
from haybale_agents.llm.backend import TextRequest
from haybale_agents.llm.capabilities import Detection, check_request, detect_server, merged
from haybale_agents.llm.endpoints import LlmEndpoint, load_endpoints, save_endpoint

LOCAL = LlmEndpoint("qwen", "Qwen", "http://localhost:11434/v1", "qwen3:8b")


def _file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "profiles.toml"
    path.write_text(text, encoding="utf-8")
    return path


# --- The file -----------------------------------------------------------------------------------


def test_an_older_file_loads_with_every_feature_unknown(tmp_path: Path) -> None:
    path = _file(tmp_path, '[endpoints.qwen]\nbase_url = "http://localhost:11434/v1"\nmodel = "q"\n')
    [endpoint] = load_endpoints(path)
    assert endpoint.features == () and endpoint.owner == ()
    assert all(endpoint.supports(f.key) is None for f in capabilities.FEATURES)


def test_the_table_is_read_and_written_as_a_sub_table(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    endpoint = LlmEndpoint(
        "qwen",
        "Qwen",
        "http://localhost:11434/v1",
        "qwen3:8b",
        features=(("temperature", True), ("image_input", False)),
        owner=("image_input",),
    )
    save_endpoint(endpoint, path)

    text = path.read_text(encoding="utf-8")
    assert "[endpoints.qwen.features]" in text
    assert 'owner = ["image_input"]' in text
    assert load_endpoints(path) == [endpoint]
    assert endpoint.supports("temperature") is True
    assert endpoint.supports("image_input") is False
    assert endpoint.supports("seed") is None


def test_saving_again_replaces_the_table_and_keeps_other_keys_in_place(tmp_path: Path) -> None:
    path = tmp_path / "profiles.toml"
    save_endpoint(
        LlmEndpoint("qwen", "Qwen", "http://localhost:11434/v1", "q", features=(("seed", True),)), path
    )
    changed = LlmEndpoint(
        "qwen",
        "Qwen",
        "http://localhost:11434/v1",
        "q",
        key_env="K",
        timeout_s=30,
        features=(("stop", False),),
    )
    save_endpoint(changed, path)
    assert load_endpoints(path) == [changed]

    save_endpoint(LlmEndpoint("qwen", "Qwen", "http://localhost:11434/v1", "q"), path)
    assert "features" not in path.read_text(encoding="utf-8")


def test_a_feature_this_version_does_not_know_is_kept_and_ignored(tmp_path: Path) -> None:
    path = _file(
        tmp_path,
        '[endpoints.qwen]\nbase_url = "http://localhost:11434/v1"\nmodel = "q"\n\n'
        "[endpoints.qwen.features]\ntemperature = true\naudio_input = true\n",
    )
    [endpoint] = load_endpoints(path)
    assert endpoint.supports("temperature") is True
    save_endpoint(endpoint, path)
    assert "audio_input = true" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("features", "message"),
    [
        ('features = "all"', "'features' must be a table"),
        ("features = { temperature = 1 }", "features.temperature must be true or false"),
        ('features = { owner = "temperature" }', "features.owner must be a list"),
    ],
)
def test_a_wrong_table_is_refused(tmp_path: Path, features: str, message: str) -> None:
    path = _file(
        tmp_path, f'[endpoints.qwen]\nbase_url = "http://localhost:11434/v1"\nmodel = "q"\n{features}\n'
    )
    with pytest.raises(ProfileError, match=message):
        load_endpoints(path)


# --- The check ----------------------------------------------------------------------------------


def test_the_check_leaves_out_what_is_not_supported_and_names_what_is_unknown() -> None:
    endpoint = LlmEndpoint(
        "q", "Local (qwen3)", "http://localhost:1/v1", "m", features=(("temperature", False),)
    )
    checked = check_request(endpoint, TextRequest("hi", temperature=0.5, max_tokens=9))

    assert checked.request == TextRequest("hi", max_tokens=9)
    assert checked.warnings == ("Temperature: Local (qwen3) does not support it, so it is not sent",)
    assert checked.unknown == ("max_tokens",)


def test_a_setting_left_empty_is_not_checked() -> None:
    endpoint = LlmEndpoint("q", "Q", "http://localhost:1/v1", "m", features=(("temperature", False),))
    checked = check_request(endpoint, TextRequest("hi"))
    assert checked.warnings == () and checked.unknown == ()


def test_detection_keeps_what_the_owner_set() -> None:
    found = Detection("Ollama (q)", {"image_input": True, "embeddings": False})
    assert merged({"image_input": False, "seed": True}, ["image_input"], found) == {
        "image_input": False,
        "seed": True,
        "embeddings": False,
    }


# --- Detection, against a fake server ------------------------------------------------------------


def _at(fake_openai: Any, model: str = "fake-model") -> LlmEndpoint:
    return LlmEndpoint("fake", "Fake", fake_openai.base_url, model)


def test_ollama_tells_its_models_abilities(fake_openai: Any) -> None:
    fake_openai.native["POST /api/show"] = {"capabilities": ["completion", "vision", "thinking"]}

    found = detect_server(_at(fake_openai), key="sk-test")

    assert found == Detection(
        "Ollama (fake-model)", {"image_input": True, "reasoning_effort": True, "embeddings": False}
    )
    show = next(r for r in fake_openai.requests if r["path"] == "/api/show")
    assert show["body"] == {"model": "fake-model"}
    assert show["headers"]["Authorization"] == "Bearer sk-test"


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        ("vlm", {"image_input": True, "embeddings": False}),
        ("llm", {"image_input": False, "embeddings": False}),
        ("embeddings", {"image_input": False, "embeddings": True}),
    ],
)
def test_lm_studio_tells_its_models_type(fake_openai: Any, kind: str, values: dict[str, bool]) -> None:
    fake_openai.native["GET /api/v0/models/org%2Fmodel"] = {"id": "org/model", "type": kind}

    found = detect_server(_at(fake_openai, "org/model"))

    assert found == Detection("LM Studio (org/model)", values)


def test_a_server_that_tells_nothing_leaves_everything_unknown(fake_openai: Any) -> None:
    assert detect_server(_at(fake_openai)) == capabilities.NOTHING


def test_a_server_that_cannot_be_reached_leaves_everything_unknown() -> None:
    assert detect_server(LlmEndpoint("x", "X", "http://127.0.0.1:9/v1", "m")) == capabilities.NOTHING


def test_openrouter_tells_each_models_parameters_and_inputs(
    fake_openai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    listing = {
        "data": [
            {"id": "other/model", "supported_parameters": ["seed"]},
            {
                "id": "fake-model",
                "supported_parameters": ["temperature", "max_tokens", "structured_outputs", "reasoning"],
                "architecture": {"input_modalities": ["text", "image"]},
            },
        ]
    }
    fake_openai.native["GET /v1/models"] = listing

    found = capabilities._openrouter(_at(fake_openai), {})

    assert found == Detection(
        "OpenRouter (fake-model)",
        {
            "temperature": True,
            "top_p": False,
            "max_tokens": True,
            "seed": False,
            "stop": False,
            "reasoning_effort": True,
            "structured_output": True,
            "image_input": True,
        },
    )


def test_openrouter_is_known_by_its_host(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    monkeypatch.setattr(
        capabilities,
        "_openrouter",
        lambda endpoint, headers: asked.append(endpoint.name) or capabilities.NOTHING,
    )
    detect_server(LlmEndpoint("or", "OR", "https://openrouter.ai/api/v1", "m"))
    assert asked == ["or"]


def test_each_feature_a_node_setting_uses_has_that_settings_name_and_label() -> None:
    from haybale_agents.nodes.ask_llm import AskLlmSettings

    for item in capabilities.FEATURES:
        if item.field is None:
            continue
        descriptor = next(vars(c)[item.field] for c in AskLlmSettings.__mro__ if item.field in vars(c))
        assert descriptor._label == item.setting_label, item.key  # the card and the panel say the same word
