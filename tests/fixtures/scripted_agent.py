# Derived from examples/echo_agent.py of agent-client-protocol 1.1.0
# (https://github.com/agentclientprotocol/python-sdk), Copyright the ACP python-sdk
# authors, licensed under the Apache License, Version 2.0:
# https://www.apache.org/licenses/LICENSE-2.0
# Changed: scripted answers for the tests (tool calls, permissions, a slow turn, an
# exit, stderr output, a child process) and a report of what the client sent.
"""A scripted ACP agent for the tests: no network, no model.

It echoes a prompt back in two chunks, unless the prompt is one of these:

- ``/report``: answers with JSON of what it was given (cwd, MCP servers, client
  capabilities, a few environment variables).
- ``/tool``: reports a tool call, completes it, then says ``done``.
- ``/permit``: asks permission for an edit, then says which option it got.
- ``/slow``: says ``working``, then waits until the turn is cancelled.
- ``/give-up``: ends the turn with the stop reason ``cancelled`` nobody asked for.
- ``/exit``: exits with code 3 in the middle of the turn.
- ``/stderr``: writes 300 kB to stderr, then says ``survived``.
- ``/spawn``: starts a child process and answers with its pid.

With ``SCRIPTED_AGENT_AUTH=1`` in its environment, ``session/new`` answers
*authentication required*.
"""

import asyncio
import json
import os
import subprocess
import sys
from typing import Any
from uuid import uuid4

from acp import (
    PROTOCOL_VERSION,
    Agent,
    InitializeResponse,
    NewSessionResponse,
    PromptResponse,
    RequestError,
    run_agent,
)
from acp.interfaces import Client
from acp.schema import (
    AgentMessageChunk,
    AuthMethodAgent,
    ClientCapabilities,
    Implementation,
    PermissionOption,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
)


class ScriptedAgent(Agent):
    _conn: Client

    def __init__(self) -> None:
        self.capabilities: dict[str, Any] = {}
        self.sessions: dict[str, dict[str, Any]] = {}
        self.cancelled: dict[str, asyncio.Event] = {}

    def on_connect(self, conn: Client) -> None:
        self._conn = conn

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: ClientCapabilities | None = None,
        client_info: Implementation | None = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        if client_capabilities is not None:
            self.capabilities = client_capabilities.model_dump(mode="json", by_alias=True, exclude_none=True)
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_info=Implementation(name="scripted-agent", title="Scripted agent", version="1.0"),
            auth_methods=[AuthMethodAgent(id="login", name="scripted login")],
        )

    async def new_session(
        self, cwd: str, mcp_servers: list[Any] | None = None, **kwargs: Any
    ) -> NewSessionResponse:
        if os.environ.get("SCRIPTED_AGENT_AUTH") == "1":
            raise RequestError.auth_required()
        session_id = uuid4().hex
        self.sessions[session_id] = {
            "cwd": cwd,
            "mcp_servers": [
                server.model_dump(mode="json", by_alias=True, exclude_none=True)
                for server in mcp_servers or []
            ],
        }
        self.cancelled[session_id] = asyncio.Event()
        return NewSessionResponse(session_id=session_id)

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        self.cancelled[session_id].set()

    async def _say(self, session_id: str, text: str) -> None:
        await self._conn.session_update(
            session_id=session_id, update=AgentMessageChunk(content=TextContentBlock(type="text", text=text))
        )

    async def prompt(self, session_id: str, prompt: list[Any], **kwargs: Any) -> PromptResponse:
        text = "".join(getattr(block, "text", "") for block in prompt).strip()
        cancelled = self.cancelled[session_id]
        cancelled.clear()
        if text == "/report":
            env = {
                name: os.environ.get(name) for name in ("FARMHAND_PRINCIPAL", "SCRIPTED_SECRET", "LEAKED")
            }
            report = {**self.sessions[session_id], "capabilities": self.capabilities, "env": env}
            await self._say(session_id, json.dumps(report))
        elif text == "/tool":
            await self._conn.session_update(
                session_id=session_id,
                update=ToolCallStart(
                    tool_call_id="t1",
                    title="Read the graph",
                    kind="read",
                    status="pending",
                    raw_input={"id": 7},
                ),
            )
            await self._conn.session_update(
                session_id=session_id,
                update=ToolCallProgress(tool_call_id="t1", status="completed", raw_output={"nodes": 3}),
            )
            await self._say(session_id, "done")
        elif text == "/permit":
            response = await self._conn.request_permission(
                session_id=session_id,
                tool_call=ToolCallUpdate(tool_call_id="p1", title="Write hello.txt", kind="edit"),
                options=[
                    PermissionOption(option_id="yes", name="Allow once", kind="allow_once"),
                    PermissionOption(option_id="no", name="Reject", kind="reject_once"),
                ],
            )
            outcome = response.outcome
            chosen = getattr(outcome, "option_id", None) or outcome.outcome
            await self._say(session_id, f"chose {chosen}")
            if cancelled.is_set():
                return PromptResponse(stop_reason="cancelled")
        elif text == "/slow":
            await self._say(session_id, "working")
            try:
                await asyncio.wait_for(cancelled.wait(), 30)
            except TimeoutError:
                return PromptResponse(stop_reason="end_turn")
            return PromptResponse(stop_reason="cancelled")
        elif text == "/give-up":
            await self._say(session_id, "giving up")
            return PromptResponse(stop_reason="cancelled")
        elif text == "/exit":
            await self._say(session_id, "bye")
            sys.stderr.write("scripted agent: exiting on request\n")
            sys.stderr.flush()
            os._exit(3)
        elif text == "/stderr":
            for _ in range(3000):
                sys.stderr.write("x" * 99 + "\n")
            sys.stderr.flush()
            await self._say(session_id, "survived")
        elif text == "/spawn":
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            await self._say(session_id, str(child.pid))
        else:
            middle = len(text) // 2
            await self._say(session_id, text[:middle])
            await self._say(session_id, text[middle:])
        return PromptResponse(stop_reason="end_turn")


async def main() -> None:
    await run_agent(ScriptedAgent())


if __name__ == "__main__":
    asyncio.run(main())
