"""The LLM nodes' image input (#23): the encoding, what a server and an agent program get, and the nodes."""

from __future__ import annotations

import base64
import importlib
import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest
from chat_support import scripted_profile  # noqa: F401  (loads the scripted recipe)
from haybale_image.value import ImageValue, Layout
from llm_support import Reply
from PIL import Image

from haybale_agents.chat.profiles import profiles_path
from haybale_agents.llm.agent_backend import AgentBackend
from haybale_agents.llm.backend import LlmError, TextRequest
from haybale_agents.llm.client import HttpEndpointBackend
from haybale_agents.llm.endpoints import LlmEndpoint, save_endpoint
from haybale_agents.llm.images import EncodedImage, encode_image

ASK = ("haybale_agents.nodes.ask_llm", "AskLlmNode")
STREAM = ("haybale_agents.nodes.stream_llm", "StreamLlmNode")


def _picture(width: int, height: int, channels: int = 3, value: int = 200) -> ImageValue:
    shape = (height, width) if channels == 1 else (height, width, channels)
    return ImageValue.from_array(np.full(shape, value, dtype=np.uint8))


def _decoded(image: EncodedImage) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(image.data)))


# --- The encoding -------------------------------------------------------------------------------


def test_an_image_is_sent_as_jpeg_shrunk_to_the_max_size() -> None:
    encoded = encode_image(_picture(2000, 1000), 1024)

    assert encoded is not None
    assert encoded.mime_type == "image/jpeg"
    assert encoded.data_url.startswith("data:image/jpeg;base64,")
    picture = _decoded(encoded)
    assert picture.format == "JPEG" and picture.size == (1024, 512)
    assert (encoded.width, encoded.height) == (1024, 512)


def test_no_max_size_or_a_small_image_keeps_the_size() -> None:
    assert _decoded(encode_image(_picture(2000, 1000), None)).size == (2000, 1000)  # type: ignore[arg-type]
    assert _decoded(encode_image(_picture(300, 200), 1024)).size == (300, 200)  # type: ignore[arg-type]


def test_gray_stays_gray_and_transparency_is_laid_on_white() -> None:
    gray = encode_image(_picture(8, 8, channels=1), 1024)
    assert gray is not None and _decoded(gray).mode == "L"

    clear = np.zeros((8, 8, 4), dtype=np.uint8)  # fully transparent black
    flat = encode_image(ImageValue.from_array(clear), 1024)
    assert flat is not None
    picture = _decoded(flat)
    assert picture.mode == "RGB" and min(picture.getpixel((4, 4))) > 240  # type: ignore[arg-type]


def test_no_image_or_an_empty_one_sends_none() -> None:
    assert encode_image(None, 1024) is None
    assert encode_image(ImageValue.empty(Layout.RGB), 1024) is None


def test_the_same_picture_has_the_same_digest() -> None:
    first = encode_image(_picture(64, 64), 1024)
    again = encode_image(_picture(64, 64), 1024)
    other = encode_image(_picture(64, 64, value=10), 1024)
    assert first is not None and again is not None and other is not None
    assert first.digest == again.digest != other.digest


# --- What a server and an agent program get -----------------------------------------------------


def test_a_server_gets_an_image_url_part(fake_openai: Any, chat_home: Path) -> None:
    endpoint = LlmEndpoint("fake", "Fake", fake_openai.base_url, "fake-model", timeout_s=5)
    image = encode_image(_picture(16, 16), 1024)

    HttpEndpointBackend(endpoint).complete(TextRequest(prompt="What is it?", system="Be brief", image=image))

    messages = fake_openai.requests[-1]["body"]["messages"]
    assert messages[0] == {"role": "system", "content": "Be brief"}
    assert messages[1] == {
        "role": "user",
        "content": [
            {"type": "text", "text": "What is it?"},
            {"type": "image_url", "image_url": {"url": image.data_url}},  # type: ignore[union-attr]
        ],
    }


def test_a_server_without_an_image_gets_plain_text(fake_openai: Any, chat_home: Path) -> None:
    endpoint = LlmEndpoint("fake", "Fake", fake_openai.base_url, "fake-model", timeout_s=5)
    HttpEndpointBackend(endpoint).complete(TextRequest(prompt="Q"))
    assert fake_openai.requests[-1]["body"]["messages"] == [{"role": "user", "content": "Q"}]


def test_an_agent_program_gets_an_image_block(chat_home: Path) -> None:
    image = encode_image(_picture(16, 16), 1024)
    backend = AgentBackend(LlmEndpoint("scripted", "Scripted", program="scripted"), start_timeout=20)

    result = backend.complete(TextRequest(prompt="/blocks", image=image))

    assert json.loads(result.text) == [
        {"type": "text", "text": "/blocks"},
        {"type": "image", "mime_type": "image/jpeg", "data": image.data},  # type: ignore[union-attr]
    ]


# --- The nodes ----------------------------------------------------------------------------------


@pytest.fixture
def graph(library_system: Any) -> Any:
    from haywire.api.workbench import BaseGraph
    from haywire.core.graph.scheduler import SyncScheduler

    return BaseGraph(filestem="LLM Image Test Graph", validation_scheduler=SyncScheduler())


def _node(graph: Any, module: str, name: str) -> Any:
    cls = getattr(importlib.import_module(module), name)
    wrapper = graph.create_node_wrapper(cls.class_identity.registry_key, position=(0, 0))
    assert wrapper is not None
    return wrapper.node


def _context() -> MagicMock:
    context = MagicMock()
    context.control_pin = ""
    context.cancel = None
    return context


def _warnings(node: Any) -> list[str]:
    return [w.message for w in node.wrapper.state.warnings if w.kind in ("llm", "llm-features")]


def _with_features(fake_openai: Any, *features: tuple[str, bool]) -> None:
    save_endpoint(
        LlmEndpoint("fake", "Fake", fake_openai.base_url, "fake-model", timeout_s=5, features=features),
        profiles_path(),
    )


def _state(node: Any, name: str) -> Any:
    return node.settings._effective_ui_state(name)


@pytest.mark.parametrize("module", [ASK, STREAM])
def test_image_input_adds_and_removes_the_image_inlet(graph: Any, module: tuple[str, str]) -> None:
    from haywire.api import UiState

    node = _node(graph, *module)
    assert "image" not in node.ports
    assert _state(node, "max_image_size") == UiState.HIDDEN

    node.settings.use_image = True
    assert "image" in node.ports
    assert _state(node, "max_image_size") == UiState.NORMAL

    node.settings.use_image = False
    assert "image" not in node.ports
    assert _state(node, "max_image_size") == UiState.HIDDEN


def test_ask_sends_the_image_shrunk(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    _with_features(fake_openai, ("image_input", True))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.use_image = True
    node.settings.max_image_size = 100

    node.worker(_context(), prompt="Describe it", image=_picture(400, 200))

    parts = fake_openai.requests[-1]["body"]["messages"][-1]["content"]
    url = parts[1]["image_url"]["url"]
    picture = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert picture.size == (100, 50)
    assert node.ports["text"].get_value() == "Hello"


def test_image_input_off_sends_no_image(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    _with_features(fake_openai, ("image_input", True))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"

    node.worker(_context(), prompt="Q", image=_picture(16, 16))  # an image left from before

    assert fake_openai.requests[-1]["body"]["messages"] == [{"role": "user", "content": "Q"}]


def test_an_empty_image_sends_the_prompt_alone(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    _with_features(fake_openai)
    node.settings.use_image = True

    node.worker(_context(), prompt="Q", image=ImageValue.empty(Layout.RGB))

    assert fake_openai.requests[-1]["body"]["messages"] == [{"role": "user", "content": "Q"}]
    assert _warnings(node) == []


def test_the_same_frame_keeps_the_answer_and_a_new_one_asks_again(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _with_features(fake_openai, ("image_input", True))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.use_image = True

    node.worker(_context(), prompt="Q", image=_picture(32, 32))
    node.worker(_context(), prompt="Q", image=_picture(32, 32))
    assert len(fake_openai.requests) == 1

    node.worker(_context(), prompt="Q", image=_picture(32, 32, value=10))
    assert len(fake_openai.requests) == 2


@pytest.mark.parametrize("module", [ASK, STREAM])
def test_an_endpoint_without_images_greys_out_image_input(
    graph: Any, chat_home: Path, fake_openai: Any, module: tuple[str, str]
) -> None:
    from haywire.api import UiState

    _with_features(fake_openai, ("image_input", False))
    node = _node(graph, *module)
    node.settings.endpoint = "fake"
    assert _state(node, "use_image") == UiState.DISABLED

    node.settings.use_image = True  # set anyway (a graph from another machine): it warns
    assert _state(node, "use_image") == UiState.NORMAL
    assert _warnings(node) == ["Image input: Fake does not support it, so it is not sent"]


def test_an_endpoint_without_images_gets_the_prompt_alone(
    graph: Any, chat_home: Path, fake_openai: Any
) -> None:
    _with_features(fake_openai, ("image_input", False))
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.use_image = True

    node.worker(_context(), prompt="Q", image=_picture(16, 16))

    assert fake_openai.requests[-1]["body"]["messages"] == [{"role": "user", "content": "Q"}]
    assert node.ports["text"].get_value() == "Hello"  # the call still runs
    assert _warnings(node) == ["Image input: Fake does not support it, so it is not sent"]


def test_a_refused_image_of_unknown_support_is_named(graph: Any, chat_home: Path, fake_openai: Any) -> None:
    _with_features(fake_openai)
    node = _node(graph, *ASK)
    node.settings.endpoint = "fake"
    node.settings.use_image = True
    fake_openai.reply = Reply(status=400, body={"error": {"message": "image_url is not supported"}})

    with pytest.raises(LlmError) as raised:
        node.worker(_context(), prompt="Q", image=_picture(16, 16))

    message = str(raised.value)
    assert message.startswith("Image input: Fake refused the request (image_url is not supported)")
    assert "Agents editor → LLM endpoints → Fake → Edit → Features" in message


def test_ask_through_an_agent_program_sends_an_image_block(graph: Any, chat_home: Path) -> None:
    save_endpoint(
        LlmEndpoint("sub", "Sub", program="scripted", features=(("image_input", True),)), profiles_path()
    )
    node = _node(graph, *ASK)
    node.settings.endpoint = "sub"
    node.settings.use_image = True

    node.worker(_context(), prompt="/blocks", image=_picture(16, 16))

    blocks = json.loads(node.ports["text"].get_value())
    assert [b["type"] for b in blocks] == ["text", "image"]
    assert blocks[1]["mime_type"] == "image/jpeg"
