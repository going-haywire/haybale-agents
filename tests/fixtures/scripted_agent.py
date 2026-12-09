# Derived from examples/echo_agent.py of agent-client-protocol 1.1.0
# (https://github.com/agentclientprotocol/python-sdk), Copyright the ACP python-sdk
# authors, licensed under the Apache License, Version 2.0:
# https://www.apache.org/licenses/LICENSE-2.0
# Changed: scripted answers for the tests (tool calls, permissions, a slow turn, an
# exit, stderr output, a child process, a title, a recall), a report of what the
# client sent, sessions stored on disk to resume or load, session/set_title, model
# options, a reconnect command and session/close.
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
- ``/title``: reports the session's title ``Scripted title``, then says ``titled``.
- ``/recall``: answers ``recall:`` and the session's earlier prompts, joined by ``|``.
- ``/answer <text>`` as the last text block: answers ``<text>``, whatever came before it.
- ``/blocks``: answers with JSON of the prompt's blocks: each one's type, and a text
  block's text or an image block's MIME type and base64 data.

- ``/pid``: answers the agent's process id and how many sessions it holds open, ``<pid> <n>``.

Every session offers ``session/close``, which forgets it; with ``SCRIPTED_AGENT_NO_CLOSE=1``
it offers none.

With ``SCRIPTED_AGENT_AUTH=1`` in its environment, ``session/new`` answers
*authentication required*.

``session/set_title`` (unstable ACP) keeps the title for ``/report`` and echoes it as
``session_info_update``, as codex-acp does; with ``SCRIPTED_AGENT_NO_TITLE=1`` it refuses.
With ``SCRIPTED_AGENT_SLOW_RECONNECT=1``, ``/mcp reconnect farmhand`` runs until cancelled.

With ``SCRIPTED_AGENT_MODELS`` (comma separated, the first is current) every session
offers those models as a config option of category ``model``, beside a ``mode`` option;
``session/set_config_option`` switches it, keeps the choice for ``/report`` and, for
``/model-update``, announces another one itself (``config_option_update``). It refuses
the model ``SCRIPTED_AGENT_REFUSE_MODEL`` names, though it offers it.
``/mcp reconnect farmhand`` answers ``Reconnected`` and is counted, not stored, as
claude-agent-acp handles it itself.

``SCRIPTED_AGENT_STORE`` names a JSON file the sessions are kept in, so another
process of the agent finds them. ``SCRIPTED_AGENT_SESSIONS`` says what it offers to
pick one up: ``resume``, ``load`` (it replays each prompt and its answer first;
``load-late`` sends the last replayed chunk after answering) or nothing.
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
    AgentCapabilities,
    PromptCapabilities,
    AgentMessageChunk,
    AgentThoughtChunk,
    CloseSessionResponse,
    SessionCloseCapabilities,
    AuthMethodAgent,
    LoadSessionResponse,
    ResumeSessionResponse,
    ClientCapabilities,
    Implementation,
    PermissionOption,
    ConfigOptionUpdate,
    SessionCapabilities,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
    SetSessionConfigOptionResponse,
    SessionInfoUpdate,
    SessionResumeCapabilities,
    SetSessionTitleResponse,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
    UserMessageChunk,
)

OFFERS = os.environ.get("SCRIPTED_AGENT_SESSIONS", "")
STORE = os.environ.get("SCRIPTED_AGENT_STORE")
MODELS = [m for m in os.environ.get("SCRIPTED_AGENT_MODELS", "").split(",") if m]


def _options(model: str | None) -> list[Any] | None:
    if not MODELS:
        return None
    return [
        SessionConfigOptionSelect(
            id="mode",
            name="Mode",
            category="mode",
            current_value="careful",
            options=[SessionConfigSelectOption(value=v, name=v.title()) for v in ("careful", "full-access")],
        ),
        SessionConfigOptionSelect(
            id="model",
            name="Model",
            category="model",
            current_value=model or MODELS[0],
            options=[SessionConfigSelectOption(value=v, name=f"Model {v}") for v in MODELS],
        ),
    ]


def _read_store() -> dict[str, Any]:
    if not STORE or not os.path.exists(STORE):
        return {}
    with open(STORE, encoding="utf-8") as handle:
        return json.load(handle)


def _write_store(sessions: dict[str, Any]) -> None:
    if STORE:
        with open(STORE, "w", encoding="utf-8") as handle:
            json.dump(sessions, handle)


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
            agent_capabilities=AgentCapabilities(
                prompt_capabilities=PromptCapabilities(image=os.environ.get("SCRIPTED_AGENT_IMAGE") == "1"),
                load_session=OFFERS.startswith("load"),
                session_capabilities=SessionCapabilities(
                    resume=SessionResumeCapabilities() if OFFERS == "resume" else None,
                    close=None
                    if os.environ.get("SCRIPTED_AGENT_NO_CLOSE") == "1"
                    else SessionCloseCapabilities(),
                ),
            ),
        )

    def _open(
        self, session_id: str, cwd: str, mcp_servers: list[Any] | None, meta: object = None
    ) -> list[str]:
        stored = _read_store().get(session_id)
        if stored is None:
            raise RequestError.invalid_params({"sessionId": f"no session {session_id}"})
        self.sessions[session_id] = {
            "cwd": cwd,
            "mcp_servers": [
                server.model_dump(mode="json", by_alias=True, exclude_none=True)
                for server in mcp_servers or []
            ],
            "prompts": list(stored["prompts"]),
            "meta": meta,
        }
        self.cancelled[session_id] = asyncio.Event()
        return list(stored["prompts"])

    async def resume_session(
        self, session_id: str, cwd: str, mcp_servers: list[Any] | None = None, **kwargs: Any
    ) -> ResumeSessionResponse:
        self._open(session_id, cwd, mcp_servers, kwargs.get("scripted"))
        return ResumeSessionResponse(config_options=_options(None))

    async def load_session(
        self, cwd: str, session_id: str, mcp_servers: list[Any] | None = None, **kwargs: Any
    ) -> LoadSessionResponse:
        prompts = self._open(session_id, cwd, mcp_servers, kwargs.get("scripted"))
        chunks: list[Any] = []
        for text in prompts:
            chunks.append(UserMessageChunk(content=TextContentBlock(type="text", text=text)))
            chunks.append(AgentMessageChunk(content=TextContentBlock(type="text", text=f"replayed {text}")))
        late = chunks.pop() if OFFERS == "load-late" and chunks else None
        for chunk in chunks:
            await self._conn.session_update(session_id=session_id, update=chunk)
        if late is not None:

            async def send_late() -> None:
                await asyncio.sleep(0.2)
                await self._conn.session_update(session_id=session_id, update=late)

            self.late = asyncio.get_running_loop().create_task(send_late())
        return LoadSessionResponse(config_options=_options(None))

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
            "meta": kwargs.get("scripted"),
        }
        self.cancelled[session_id] = asyncio.Event()
        self.sessions[session_id]["prompts"] = []
        self._store(session_id)
        return NewSessionResponse(session_id=session_id, config_options=_options(None))

    async def set_session_title(self, session_id: str, title: str, **kwargs: Any) -> SetSessionTitleResponse:
        if os.environ.get("SCRIPTED_AGENT_NO_TITLE") == "1":
            raise RequestError.method_not_found("session/set_title")
        self.sessions[session_id]["title"] = title
        await self._conn.session_update(session_id=session_id, update=SessionInfoUpdate(title=title))
        return SetSessionTitleResponse(title=title)

    async def set_config_option(
        self, config_id: str, session_id: str, value: str | bool, **kwargs: Any
    ) -> SetSessionConfigOptionResponse:
        if config_id != "model" or value not in MODELS:
            raise RequestError.invalid_params({"configId": config_id, "value": value})
        if value == os.environ.get("SCRIPTED_AGENT_REFUSE_MODEL"):
            raise RequestError.internal_error({"refused": value})
        self.sessions[session_id]["model"] = value
        return SetSessionConfigOptionResponse(config_options=_options(str(value)))

    def _store(self, session_id: str) -> None:
        sessions = _read_store()
        sessions[session_id] = {"prompts": self.sessions[session_id]["prompts"]}
        _write_store(sessions)

    async def close_session(self, session_id: str, **kwargs: Any) -> CloseSessionResponse:
        self.sessions.pop(session_id, None)
        self.cancelled.pop(session_id, None)
        return CloseSessionResponse()

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        self.cancelled[session_id].set()

    async def _say(self, session_id: str, text: str) -> None:
        await self._conn.session_update(
            session_id=session_id, update=AgentMessageChunk(content=TextContentBlock(type="text", text=text))
        )

    async def prompt(self, session_id: str, prompt: list[Any], **kwargs: Any) -> PromptResponse:
        text = "".join(getattr(block, "text", "") for block in prompt).strip()
        last = getattr(prompt[-1], "text", "") if prompt else ""
        if last.startswith("/answer "):
            await self._say(session_id, last[len("/answer ") :])
            return PromptResponse(stop_reason="end_turn")
        if text == "/blocks":
            blocks = [
                {"type": block.type, "text": block.text}
                if block.type == "text"
                else {
                    "type": block.type,
                    "mime_type": getattr(block, "mime_type", None),
                    "data": getattr(block, "data", None),
                }
                for block in prompt
            ]
            await self._say(session_id, json.dumps(blocks))
            return PromptResponse(stop_reason="end_turn")
        if text == "/mcp reconnect farmhand":
            session = self.sessions[session_id]
            session["reconnected"] = session.get("reconnected", 0) + 1
            if os.environ.get("SCRIPTED_AGENT_SLOW_RECONNECT") == "1":  # until the client cancels it
                self.cancelled[session_id].clear()
                await self.cancelled[session_id].wait()
                session["reconnect_cancelled"] = True
                return PromptResponse(stop_reason="cancelled")
            await self._say(session_id, "Reconnected farmhand")
            return PromptResponse(stop_reason="end_turn")
        cancelled = self.cancelled[session_id]
        cancelled.clear()
        earlier = list(self.sessions[session_id]["prompts"])
        self.sessions[session_id]["prompts"].append(text)
        self._store(session_id)
        if text == "/report":
            env = {
                name: os.environ.get(name)
                for name in ("FARMHAND_PRINCIPAL", "SCRIPTED_SECRET", "LEAKED", "SCRIPTED_LOCK")
            }
            report = {key: value for key, value in self.sessions[session_id].items() if key != "prompts"}
            report.update({"capabilities": self.capabilities, "env": env})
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
        elif text == "/think":
            for thought in ("Six ", "times seven."):
                await self._conn.session_update(
                    session_id=session_id,
                    update=AgentThoughtChunk(content=TextContentBlock(type="text", text=thought)),
                )
            await self._say(session_id, "42")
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
        elif text == "/title":
            await self._conn.session_update(
                session_id=session_id, update=SessionInfoUpdate(title="Scripted title")
            )
            await self._say(session_id, "titled")
        elif text == "/model-update":
            await self._conn.session_update(
                session_id=session_id, update=ConfigOptionUpdate(config_options=_options(MODELS[-1]) or [])
            )
            await self._say(session_id, "updated")
        elif text == "/recall":
            await self._say(session_id, "recall: " + " | ".join(earlier))
        elif text == "/pid":
            await self._say(session_id, f"{os.getpid()} {len(self.sessions)}")
        elif text == "/spawn":
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            await self._say(session_id, str(child.pid))
        else:
            middle = len(text) // 2
            await self._say(session_id, text[:middle])
            await self._say(session_id, text[middle:])
        return PromptResponse(stop_reason="end_turn")


async def main() -> None:
    await run_agent(ScriptedAgent(), use_unstable_protocol=True)


if __name__ == "__main__":
    asyncio.run(main())
