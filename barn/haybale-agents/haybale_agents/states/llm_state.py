"""LlmState — the LLM endpoints of this machine: read, written and tried by an admin."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from haybale_agents.chat.profiles import profiles_path
from haybale_agents.chat.signals import ProfilesChanged
from haybale_agents.llm.agent_backend import AgentBackend, AgentProbe
from haybale_agents.llm.backend import Cancelled, LlmError
from haybale_agents.llm.capabilities import Detection, detect_server
from haybale_agents.llm.client import HttpEndpointBackend
from haybale_agents.llm.endpoints import (
    LlmEndpoint,
    delete_endpoint,
    load_endpoints,
    save_endpoint,
)
from haywire.api.workbench import AppState, state

logger = logging.getLogger(__name__)

PROBE_TIMEOUT_S = 60.0
"""How long each start step of an agent program's probe may take."""


@state(
    label="LLM endpoints",
    description="The LLM endpoints the LLM nodes call, servers and agent programs: the profiles file's [endpoints] tables",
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
        """Try ``endpoint`` off the event loop, at no cost in tokens; return the outcome in words.

        A server is asked for its models (``GET /models``); one that does not list models can
        still answer. An agent program is started and opens a session, with no prompt.

        Raises:
            LlmError: The server cannot be reached, or answered with an error; the message says why.
        """
        if endpoint.is_agent:
            probe = await self.probe_agent(endpoint)
            words = f"{probe.agent} started and opened a session"
            if not probe.checked:
                words += f"; the recipe is not checked with this version ({probe.checked_text})"
            if probe.models is None:
                return f"{words}; it offers no model choice"
            wanted = endpoint.model or probe.models.current
            if not probe.models.offers(wanted):
                return f"{words}, but it does not offer the model {wanted}"
            return f"{words}; it answers with {probe.models.label(wanted)}"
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

    async def probe_agent(self, endpoint: LlmEndpoint) -> AgentProbe:
        """Start agent program ``endpoint`` with no prompt, off the event loop: who answers, and its models.

        Raises:
            LlmError: The agent did not start, wants a sign-in, or is not the recipe's.
        """
        backend = AgentBackend(endpoint, start_timeout=PROBE_TIMEOUT_S)
        try:
            return await asyncio.to_thread(backend.probe)
        except Cancelled:
            raise LlmError(f"{endpoint.name}: cancelled") from None

    async def detect_features(self, endpoint: LlmEndpoint) -> Detection:
        """Ask server ``endpoint``'s own API what its model supports, off the event loop; it costs no tokens.

        A server that tells nothing gives an empty detection, never an error. An agent
        program's features come with :meth:`probe_agent`.
        """
        key = os.environ.get(endpoint.key_env, "") if endpoint.key_env else None
        return await asyncio.to_thread(detect_server, endpoint, key or None)

    def _emit(self) -> None:
        # Only a container-built state has a dispatcher; a state built alone (tests) stays silent.
        if hasattr(self, "_dispatcher"):
            self._signal_emit(ProfilesChanged())
