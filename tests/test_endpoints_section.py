"""The Agents editor's LLM endpoints: rows, add, edit, delete, Try, and the refusals of the file."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from nicegui import ui
from nicegui.testing import User
from nicegui.testing.user_simulation import user_simulation

from chat_support import scripted_profile_toml, until
from editor_support import backends, make_context, make_state, open_editors
from haybale_agents.editors.agents_editor import AgentsEditor
from haybale_agents.llm.endpoints import LlmEndpoint, load_endpoints, save_endpoint
from haybale_agents.states.chat_state import ChatState
from haybale_agents.states.llm_state import LlmState
from llm_support import Reply

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

ONE_AGENT = scripted_profile_toml("viewer", "chat-view", sandboxed=True)


@pytest.fixture(params=backends())
def anyio_backend(request: pytest.FixtureRequest) -> object:
    return request.param


@pytest.fixture
async def user() -> AsyncGenerator[User, None]:
    async with user_simulation() as u:
        yield u


@pytest.fixture
def state(chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ChatState:
    return make_state(tmp_path, ONE_AGENT, monkeypatch)


async def _notified(user: User, text: str) -> None:
    """Wait until a notification contains ``text``: *Try* shows its outcome so, not in the row."""
    await until(lambda: any(text in message for message in user.notify.messages))


def _endpoints(state: ChatState) -> list[LlmEndpoint]:
    return load_endpoints(state.profiles_path)


@pytest.mark.anyio
async def test_no_endpoint_shows_what_one_is(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    await user.should_see(marker="endpoints-none")
    await user.should_see(marker="agent-row-viewer")


@pytest.mark.anyio
async def test_add_writes_the_endpoint_and_shows_its_row(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="endpoint-add").click()
    await user.should_see(marker="endpoint-dialog")
    user.find(marker="endpoint-kind-server").click()
    user.find(marker="endpoint-dialog-name").type("qwen")
    user.find(marker="endpoint-dialog-label").type("Qwen on Ollama")
    user.find(marker="endpoint-dialog-url").type("http://localhost:11434/v1")
    user.find(marker="endpoint-dialog-model").type("qwen3:8b")
    user.find(marker="endpoint-dialog-timeout").clear().type("30")
    user.find(marker="endpoint-dialog-save").click()

    await until(lambda: _endpoints(state) != [])
    assert _endpoints(state) == [
        LlmEndpoint("qwen", "Qwen on Ollama", "http://localhost:11434/v1", "qwen3:8b", None, 30.0)
    ]
    await user.should_see(marker="endpoint-row-qwen")
    await user.should_see(marker="endpoint-where-qwen", content="this machine")
    await user.should_see("qwen · no key · timeout 30 s")


@pytest.mark.anyio
async def test_the_dialog_shows_the_files_refusal(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="endpoint-add").click()
    user.find(marker="endpoint-kind-server").click()
    user.find(marker="endpoint-dialog-name").type("lan")
    user.find(marker="endpoint-dialog-url").type("http://192.168.1.20:11434/v1")
    user.find(marker="endpoint-dialog-model").type("m")
    user.find(marker="endpoint-dialog-key-env").type("LAN_KEY")
    user.find(marker="endpoint-dialog-save").click()

    await user.should_see("the key would cross the network unencrypted")
    assert _endpoints(state) == []


@pytest.mark.anyio
async def test_an_endpoint_may_not_take_an_agents_name(user: User, state: ChatState) -> None:
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="endpoint-add").click()
    user.find(marker="endpoint-kind-server").click()
    user.find(marker="endpoint-dialog-name").type("viewer")
    user.find(marker="endpoint-dialog-url").type("http://localhost:1/v1")
    user.find(marker="endpoint-dialog-model").type("m")
    user.find(marker="endpoint-dialog-save").click()

    await user.should_see("share a name")


@pytest.mark.anyio
async def test_edit_and_delete(user: User, state: ChatState) -> None:
    save_endpoint(LlmEndpoint("qwen", "Qwen", "http://localhost:11434/v1", "qwen3:8b"), state.profiles_path)
    await open_editors(user, state, make_context(state, None), AgentsEditor)

    user.find(marker="endpoint-edit-qwen").click()
    user.find(marker="endpoint-dialog-model").clear().type("qwen3:14b")
    user.find(marker="endpoint-dialog-save").click()
    await until(lambda: _endpoints(state)[0].model == "qwen3:14b")

    user.find(marker="endpoint-edit-qwen").click()
    user.find(marker="endpoint-dialog-delete").click()
    await user.should_see("show a missing endpoint")
    user.find(kind=ui.button, content="Delete").click()
    await until(lambda: _endpoints(state) == [])
    await user.should_not_see(marker="endpoint-row-qwen")
    await user.should_see(marker="agent-row-viewer")  # the agents stay


@pytest.mark.anyio
async def test_try_says_whether_the_model_is_listed(user: User, state: ChatState, fake_openai: Any) -> None:
    save_endpoint(LlmEndpoint("fake", "Fake", fake_openai.base_url, "fake-model"), state.profiles_path)
    save_endpoint(LlmEndpoint("typo", "Typo", fake_openai.base_url, "fake-modle"), state.profiles_path)
    await open_editors(user, state, make_context(state, None), AgentsEditor)

    user.find(marker="endpoint-try-fake").click()
    await _notified(user, "reachable; fake-model is listed")
    user.find(marker="endpoint-try-typo").click()
    await _notified(user, "fake-modle is not listed")


@pytest.mark.anyio
async def test_try_shows_why_it_failed(user: User, state: ChatState, fake_openai: Any) -> None:
    save_endpoint(
        LlmEndpoint("fake", "Fake", fake_openai.base_url, "m", key_env="FAKE_KEY_UNSET"), state.profiles_path
    )
    context = make_context(state, None)
    await open_editors(user, state, context, AgentsEditor)

    user.find(marker="endpoint-try-fake").click()
    await _notified(user, "FAKE_KEY_UNSET is not set")

    fake_openai.reply = Reply(status=500, body={"error": {"message": "boom"}})
    context.app_data[LlmState].save_endpoint(LlmEndpoint("fake", "Fake", fake_openai.base_url, "m"))
    user.find(marker="endpoint-try-fake").click()
    await _notified(user, "HTTP 500")


@pytest.mark.anyio
async def test_a_broken_endpoint_shows_the_files_error(user: User, state: ChatState) -> None:
    with state.profiles_path.open("a", encoding="utf-8") as f:
        f.write("\n[endpoints.e]\nmodel = 'm'\n")
    await open_editors(user, state, make_context(state, None), AgentsEditor)

    await user.should_see(marker="agents-file-error")
    await user.should_not_see(marker="endpoint-add")


# --- agent programs -------------------------------------------------------------------------


@pytest.mark.anyio
async def test_the_wizard_lists_the_programs_for_an_agent_program(
    user: User, state: ChatState, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))  # no real program is ever run
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="endpoint-add").click()
    user.find(marker="endpoint-kind-agent").click()

    await user.should_see(marker="endpoint-line-claude", retries=50)  # not installed here: not pickable
    await user.should_not_see(marker="endpoint-pick-claude")
    user.find(marker="endpoint-dialog-back").click()
    await user.should_see(marker="endpoint-kind-server")


@pytest.mark.anyio
async def test_an_agent_programs_form_reads_its_models_and_saves_one(
    user: User, state: ChatState, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_MODELS", "small,big")
    save_endpoint(
        LlmEndpoint("sub", "Sub", program="scripted", env=("SCRIPTED_AGENT_MODELS",)), state.profiles_path
    )
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    await user.should_see(marker="endpoint-about-sub", content="its default model · Scripted")

    user.find(marker="endpoint-edit-sub").click()
    await user.should_see(marker="endpoint-dialog-program")
    await user.should_see(
        marker="endpoint-dialog-models",
        content="2 models to choose from; its default is Model small",
        retries=100,
    )
    select = next(iter(user.find(marker="endpoint-dialog-model").elements))
    assert set(select.options) == {"", "small", "big"}
    select.set_value("big")
    user.find(marker="endpoint-dialog-save").click()
    await until(lambda: _endpoints(state)[0].model == "big")
    await user.should_see(marker="endpoint-about-sub", content="big · Scripted")


@pytest.mark.anyio
async def test_try_starts_an_agent_program_without_a_prompt(
    user: User, state: ChatState, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_MODELS", "small,big")
    save_endpoint(
        LlmEndpoint("sub", "Sub", model="big", program="scripted", env=("SCRIPTED_AGENT_MODELS",)),
        state.profiles_path,
    )
    save_endpoint(
        LlmEndpoint("gone", "Gone", model="huge", program="scripted", env=("SCRIPTED_AGENT_MODELS",)),
        state.profiles_path,
    )
    await open_editors(user, state, make_context(state, None), AgentsEditor)

    await user.should_see(marker="endpoint-where-sub", content="agent program")
    user.find(marker="endpoint-try-sub").click()
    await _notified(user, "Sub: Scripted agent 1.0 started and opened a session; it answers with Model big")
    await user.should_not_see(marker="endpoint-tried-sub")  # never in the row
    user.find(marker="endpoint-try-gone").click()
    await _notified(user, "does not offer the model huge")


# --- features -------------------------------------------------------------------------------


def _toggle(user: User, key: str) -> Any:
    return next(iter(user.find(marker=f"endpoint-feature-{key}").elements))


@pytest.mark.anyio
async def test_a_row_shows_what_its_endpoint_supports(user: User, state: ChatState) -> None:
    save_endpoint(
        LlmEndpoint(
            "qwen",
            "Qwen",
            "http://localhost:11434/v1",
            "q",
            features=(("temperature", True), ("max_tokens", True), ("image_input", False)),
        ),
        state.profiles_path,
    )
    save_endpoint(LlmEndpoint("old", "Old", "http://localhost:11434/v1", "q"), state.profiles_path)
    await open_editors(user, state, make_context(state, None), AgentsEditor)

    await user.should_see(
        marker="endpoint-features-qwen",
        content="Supported: Temperature, Max tokens · Not supported: Image input · 6 unknown",
    )
    await user.should_see(marker="endpoint-features-old", content="Features: all unknown")


@pytest.mark.anyio
async def test_a_servers_features_are_read_when_its_model_is_set_and_the_owner_corrects_one(
    user: User, state: ChatState, fake_openai: Any
) -> None:
    fake_openai.native["POST /api/show"] = {"capabilities": ["completion", "vision"]}
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="endpoint-add").click()
    user.find(marker="endpoint-kind-server").click()
    user.find(marker="endpoint-dialog-name").type("fake")
    user.find(marker="endpoint-dialog-url").type(fake_openai.base_url)
    user.find(marker="endpoint-dialog-model").type("fake-model").trigger("blur")

    await user.should_see(
        marker="endpoint-features-source", content="read from Ollama (fake-model)", retries=50
    )
    assert _toggle(user, "image_input").value == "yes"
    assert _toggle(user, "temperature").value == "unknown"
    _toggle(user, "temperature").set_value("no")
    await user.should_see(marker="endpoint-feature-why-temperature", content="you set this")
    user.find(marker="endpoint-dialog-save").click()

    await until(lambda: _endpoints(state) != [])
    [saved] = _endpoints(state)
    assert dict(saved.features) == {
        "temperature": False,
        "image_input": True,
        "reasoning_effort": False,
        "embeddings": False,
    }
    assert saved.owner == ("temperature",)


@pytest.mark.anyio
async def test_reading_again_keeps_what_the_owner_set(
    user: User, state: ChatState, fake_openai: Any
) -> None:
    fake_openai.native["POST /api/show"] = {"capabilities": ["vision"]}
    save_endpoint(
        LlmEndpoint(
            "fake",
            "Fake",
            fake_openai.base_url,
            "fake-model",
            features=(("image_input", False),),
            owner=("image_input",),
        ),
        state.profiles_path,
    )
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    user.find(marker="endpoint-edit-fake").click()
    await user.should_see(marker="endpoint-feature-why-image_input", content="you set this")

    user.find(marker="endpoint-features-again").click()
    await user.should_see(marker="endpoint-features-source", content="read from Ollama", retries=50)
    assert _toggle(user, "image_input").value == "no"
    assert _toggle(user, "embeddings").value == "no"


@pytest.mark.anyio
async def test_an_agent_programs_features_come_from_its_start(
    user: User, state: ChatState, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCRIPTED_AGENT_IMAGE", "1")
    save_endpoint(
        LlmEndpoint("sub", "Sub", program="scripted", env=("SCRIPTED_AGENT_IMAGE",)), state.profiles_path
    )
    await open_editors(user, state, make_context(state, None), AgentsEditor)
    await user.should_see(
        marker="endpoint-features-sub", content="Not supported: Temperature, Top P, Max tokens"
    )

    user.find(marker="endpoint-edit-sub").click()
    await user.should_see(
        marker="endpoint-features-source", content="read from the agent's start", retries=100
    )
    assert _toggle(user, "image_input").value == "yes"
    assert _toggle(user, "temperature").value == "no" and not _toggle(user, "temperature").enabled
    await user.should_see(
        marker="endpoint-feature-why-temperature", content="the agent protocol cannot carry it"
    )
    user.find(marker="endpoint-dialog-save").click()

    await until(lambda: _endpoints(state)[0].features != ())
    assert _endpoints(state)[0].features == (("image_input", True),)
