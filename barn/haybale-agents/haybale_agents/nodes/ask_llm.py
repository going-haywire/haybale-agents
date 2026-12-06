"""Ask LLM — a prompt in, the model's whole answer out, through an LLM endpoint (a server or an agent program)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from haywire.api import STRING, BaseNode, ExecutionContext, NodeType, TextWidget, bag, node

from haybale_agents.llm.backend import Cancelled, open_backend
from haybale_agents.llm.capabilities import check_request
from haybale_agents.llm.node_support import (
    CHECKED_SETTINGS,
    LlmCallSettings,
    LlmProgress,
    call,
    check_settings,
    endpoint_name,
    request_of,
    result_notes,
    show,
    show_features,
)


@node(
    label="Ask LLM",
    description="Sends a prompt to an LLM endpoint and gives out the whole answer",
    menu="agents",
    search_tags=[
        "llm",
        "ai",
        "prompt",
        "model",
        "chat",
        "completion",
        "openai",
        "ollama",
        "text",
        "agent",
        "claude",
        "codex",
    ],
    node_type=NodeType.DATA,
)
class AskLlmNode(BaseNode):
    """Sends a prompt to an LLM endpoint and gives out the whole answer as `Text`.

    Pick the `Endpoint` in the node's settings: an LLM endpoint made under *LLM endpoints* in
    the Agents editor, of either kind:

    - a **server**: an OpenAI-compatible server such as Ollama, llama-server, LM Studio or
      a hosted API, and a model on it;
    - an **agent program**: a program such as Claude Code or Codex and a model it offers,
      so your subscription answers. Each call starts the program sandboxed, with no MCP
      servers and its own tools off, sends the prompt and stops it again; the agent cannot
      reach the studio or the machine, and your own settings for it stay out where its
      recipe can keep them out. A call takes the program's start-up time on top of the
      answer.

    The graph stores only the endpoint's name, which each machine resolves to its own
    endpoint; a name this machine lacks is an error on the node, never another endpoint.
    A chat agent never answers a node.

    - `Prompt`: what to ask. An empty prompt asks nothing and gives an empty `Text`.
    - `System` (a setting): instructions the model reads first. Promote it to an inlet to
      feed it from the graph, to an outlet to pass it on, or to the card.
    - `Temperature` and `Max tokens`: left empty, the server's defaults. An answer cut off
      at `Max tokens` shows a warning on the card. An agent program gets `System` as the
      first part of the prompt.

    Each endpoint knows which of these settings it supports (*Features* in its Edit form in
    the Agents editor). A setting it does not support is greyed out while empty; set, it
    carries a warning on the card as soon as it is set, and it is left out of the request,
    so the call still runs; an agent program never takes Temperature
    or Max tokens. A setting whose support is unknown is sent: if the server refuses the
    request, the error names the setting and where to mark it.

    Without an endpoint picked, the node asks nothing and says so on its card.

    The node asks again only when the prompt, the instructions, a setting or the endpoint's
    server or model (an agent program's program or model) changes: the last answer is kept with the graph, so opening or running a
    graph again makes no new call. The answer streams in while the card counts its
    characters; stopping the graph ends the call once the graph's stop grace (2 s) is over. A server that cannot be
    reached, an error answer, a missing key and no new text for the endpoint's timeout are
    errors on the node, with the reason; so are an agent program that is not installed, not
    signed in, or silent for the endpoint's timeout. To get the answer in chunks while it arrives, use
    Stream LLM.
    """

    settings = bag(LlmCallSettings)
    progress = bag(LlmProgress)

    def init(self) -> None:
        self.add(
            STRING.as_inlet(
                "prompt",
                label="Prompt",
                widget=TextWidget.config(),
                description="What to ask the model",
            )
        )
        self.add(STRING.as_outlet("text", label="Text", description="The model's whole answer"))

    def post_init(self) -> None:
        self.settings._subscribe(self._on_settings_changed)
        check_settings(self)

    def _on_settings_changed(self, name: str, value: Any, old: Any) -> None:
        """Another endpoint or setting asks again at the next run, and is checked now."""
        if name in CHECKED_SETTINGS:
            check_settings(self)
        self.run_again()

    def worker(self, context: ExecutionContext, prompt: str = "") -> None:
        prompt = prompt or ""
        if not prompt.strip():
            self.out("text", "")
            return None
        name = endpoint_name(self)
        if name is None:
            self.out("text", "")
            return None
        request = request_of(self.settings, prompt)
        backend = open_backend(name)
        checked = check_request(backend.endpoint, request)
        key = _answer_key(name, backend.identity, checked.request)
        if getattr(self.store, "answer_key", None) == key:
            # The kept answer: what is left out now is still said, beside the notes of that answer.
            show_features(self, backend.endpoint)
            show(self, list(getattr(self.store, "answer_notes", [])))
            self.out("text", getattr(self.store, "answer", ""))
            return None
        try:
            result = call(self, context, name, request, backend=backend)
        except Cancelled:
            return None
        self.store.answer_key = key
        self.store.answer = result.text
        self.store.answer_notes = result_notes(result)
        self.out("text", result.text)
        return None


def _answer_key(name: str, identity: tuple[str, ...], request: Any) -> str:
    """Return what decides an answer, hashed: the same key gives the kept answer."""
    data = [name, list(identity), request.prompt, request.system, request.temperature, request.max_tokens]
    return hashlib.sha256(json.dumps(data).encode("utf-8")).hexdigest()
