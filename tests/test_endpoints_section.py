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

ONE_AGENT = scripted_profile_toml("viewer", "chat-view", own_tools='"locked"')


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
    await user.should_see(marker="endpoint-tried-fake", content="reachable; fake-model is listed")
    user.find(marker="endpoint-try-typo").click()
    await user.should_see(marker="endpoint-tried-typo", content="fake-modle is not listed")


@pytest.mark.anyio
async def test_try_shows_why_it_failed(user: User, state: ChatState, fake_openai: Any) -> None:
    save_endpoint(
        LlmEndpoint("fake", "Fake", fake_openai.base_url, "m", key_env="FAKE_KEY_UNSET"), state.profiles_path
    )
    context = make_context(state, None)
    await open_editors(user, state, context, AgentsEditor)

    user.find(marker="endpoint-try-fake").click()
    await user.should_see(marker="endpoint-tried-fake", content="FAKE_KEY_UNSET is not set")

    fake_openai.reply = Reply(status=500, body={"error": {"message": "boom"}})
    context.app_data[LlmState].save_endpoint(LlmEndpoint("fake", "Fake", fake_openai.base_url, "m"))
    user.find(marker="endpoint-try-fake").click()
    await user.should_see(marker="endpoint-tried-fake", content="HTTP 500")


@pytest.mark.anyio
async def test_a_broken_endpoint_shows_the_files_error(user: User, state: ChatState) -> None:
    with state.profiles_path.open("a", encoding="utf-8") as f:
        f.write("\n[endpoints.e]\nmodel = 'm'\n")
    await open_editors(user, state, make_context(state, None), AgentsEditor)

    await user.should_see(marker="agents-file-error")
    await user.should_not_see(marker="endpoint-add")
