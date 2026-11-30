"""LlmState — the LLM endpoints of this machine: read, written and tried by an admin."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from haybale_agents.chat.profiles import profiles_path
from haybale_agents.chat.signals import ProfilesChanged
from haybale_agents.llm.backend import Cancelled, LlmError
from haybale_agents.llm.client import HttpEndpointBackend
from haybale_agents.llm.endpoints import (
    LlmEndpoint,
    delete_endpoint,
    load_endpoints,
    save_endpoint,
)
from haywire.api.workbench import AppState, state

logger = logging.getLogger(__name__)


@state(
    label="LLM endpoints",
    description="The LLM endpoints the LLM nodes call: the profiles file's [endpoints] tables",
)
class LlmState(AppState):
    """The LLM endpoints in the profiles file, beside the agent profiles.

    The Agents editor writes them through this state, which tells every session
    (``ProfilesChanged``). The nodes do not need it: Ask LLM and Stream LLM resolve
    their endpoint's name from the file at each call (``llm.backend.open_backend``),
    so a graph runs the same with or without a studio.

    ```python
    state.save_endpoint(LlmEndpoint("qwen", "Qwen", "http://localhost:11434/v1", "qwen3:8b"), new=True)
    await state.try_endpoint("qwen")  # "reachable; qwen3:8b is listed"
    ```
    """

    def __init__(self) -> None:
        super().__init__()
        self._profiles_path: Path | None = None

    @property
    def profiles_path(self) -> Path:
        """Return the profiles file this state reads."""
        return self._profiles_path if self._profiles_path is not None else profiles_path()

    def endpoints(self) -> list[LlmEndpoint]:
        """Return the endpoints in the profiles file.

        Raises:
            ProfileError: If the file is wrong.
        """
        return load_endpoints(self.profiles_path)

    def save_endpoint(self, endpoint: LlmEndpoint, *, new: bool = False) -> None:
        """Write ``endpoint`` into the profiles file.

        Raises:
            ProfileError: If the endpoint is wrong, the file has an error, ``new`` and the
                name is taken, or an agent passes its key through.
        """
        save_endpoint(endpoint, self.profiles_path, new=new)
        self._emit()

    def delete_endpoint(self, name: str) -> None:
        """Remove endpoint ``name``; graphs that name it show a missing endpoint.

        Raises:
            ProfileError: If the file has an error.
        """
        delete_endpoint(name, self.profiles_path)
        self._emit()

    async def try_endpoint(self, endpoint: LlmEndpoint) -> str:
        """Ask ``endpoint``'s server for its models, off the event loop; return the outcome in words.

        It costs no tokens: ``GET /models``. A server that does not list models can still answer.

        Raises:
            LlmError: The server cannot be reached, or answered with an error; the message says why.
        """
        backend = HttpEndpointBackend(endpoint)
        try:
            models = await asyncio.to_thread(backend.list_models)
        except Cancelled:
            raise LlmError(f"{endpoint.name}: cancelled") from None
        if not models:
            return "reachable; the server lists no models"
        if endpoint.model in models:
            return f"reachable; {endpoint.model} is listed"
        shown = ", ".join(models[:8]) + (" …" if len(models) > 8 else "")
        return f"reachable, but {endpoint.model} is not listed (it lists {shown})"

    def _emit(self) -> None:
        # Only a container-built state has a dispatcher; a state built alone (tests) stays silent.
        if hasattr(self, "_dispatcher"):
            self._signal_emit(ProfilesChanged())
