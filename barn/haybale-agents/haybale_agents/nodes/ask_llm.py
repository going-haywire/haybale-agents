"""Ask LLM — a prompt in, the model's whole answer out, through an LLM endpoint (a server or an agent program)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from haybale_core.types import DICT
from haywire.api import STRING, BaseNode, ExecutionContext, NodeType, TextWidget, bag, node, setting

from haybale_agents.llm.backend import Cancelled, LlmError, open_backend
from haybale_agents.llm.capabilities import check_request
from haybale_agents.llm.node_support import (
    ANSWER_SETTINGS,
    CHECKED_SETTINGS,
    KeptProgramSettings,
    LlmProgress,
    add_image_inlet,
    call,
    check_settings,
    rebuild_image_inlet,
    show_image_size,
    endpoint_name,
    give_answer,
    request_of,
    result_notes,
    show,
    show_features,
    kept_open,
    release_program,
    show_program,
)
from haybale_agents.llm.structured import SchemaInvalid, answer_data, parse_schema


class AskLlmSettings(KeptProgramSettings):
    """Ask LLM's call settings, and the shape of the answer."""

    schema = setting[STRING](
        "",
        label="Schema",
        description=(
            "A JSON schema of an object the answer must fit, given out on Data; empty asks for text "
            "only. Promote it to an inlet to feed it from the graph"
        ),
        widget=TextWidget.config(),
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
        "json",
        "schema",
        "structured",
        "extract",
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
      so your subscription answers. The program runs sandboxed, with no MCP servers and
      its own tools off; the agent cannot reach the studio or the machine, and your own
      settings for it stay out where its recipe can keep them out. Its first call starts it,
      and it keeps running for the next ones, shared by every Ask LLM and Stream LLM on that
      endpoint; each call opens a fresh, empty session in it, so the agent knows nothing of
      an earlier call. It stops once the last graph that called it stops. A program that
      cannot close a session (Haywire checks at its start) is started for each call instead.

    The graph stores only the endpoint's name, which each machine resolves to its own
    endpoint; a name this machine lacks is an error on the node, never another endpoint.
    A chat agent never answers a node.

    - `Prompt`: what to ask. An empty prompt asks nothing and gives an empty `Text`.
    - `System` (a setting): instructions the model reads first. Promote it to an inlet to
      feed it from the graph, to an outlet to pass it on, or to the card.
    - `Temperature` and `Max tokens`: left empty, the server's defaults. An answer cut off
      at `Max tokens` shows a warning on the card. An agent program gets `System` as the
      first part of the prompt.
    - `Top P`: picks only among the likeliest words that together reach this share; empty,
      the server's default. Change it or `Temperature`, rarely both.
    - `Seed`: the same seed and request give the same answer, where the server honours it.
    - `Stop sequences`: one per line; the answer ends before the first of them the model
      writes.
    - `Reasoning effort`: how hard a reasoning model thinks before it answers (none,
      minimal, low, medium, high); default sends nothing.

    Three settings the node writes itself:

    - `Usage`: the tokens the call took, as the server counts them
      (`prompt=12 completion=80 total=92`, and `reasoning=` where the server gives it);
      empty when it gives no count, as an agent program never does.
    - `Thinking`: the model's reasoning before the answer, where the server or the agent
      gives it out; empty otherwise. The panel shows its start on one line; the expand
      button opens all of it.
    - `Program` (an agent program only): the endpoint's program, `stopped`, `starting` or
      `running`; every node on that endpoint shows the same.

    They stay in the panel; promote one to config to show it on the card, or to an outlet
    to use it in the graph.

    - `Schema`: a JSON schema of an object (top-level `"type": "object"`). Set, the answer
      also comes out on `Data` as a dict, checked against the schema; `Text` keeps the
      answer as it came. An endpoint that supports structured output keeps the answer to
      the schema; one that does not, an agent program among them, is asked for it in the
      instructions instead, which a model mostly follows. An answer that is not JSON or
      does not fit gives an empty `Data` and a warning on the card saying where it fails;
      the node does not ask again. A schema that is not valid is an error on the node.
      Empty, `Data` is an empty dict.

    - `Image input`: on, the node gets an `Image` inlet, and the model looks at the picture
      with the prompt, so a camera frame can be described, classified or counted. The
      picture is sent as JPEG, its longest side shrunk to `Max image size` (1024 pixels by
      default; empty sends it as it is): a model shrinks a larger one itself, so more
      pixels cost upload time, not quality. An empty image sends the prompt alone. Each new
      picture is a new call, paid like any other: to describe a live camera now and then,
      not every frame, let a sample or exec node pass a frame only as often as you want an
      answer.

    Each endpoint knows which of these settings it supports (*Features* in its Edit form in
    the Agents editor). A setting it does not support is greyed out while empty; set, it
    carries a warning on the card as soon as it is set, and it is left out of the request,
    so the call still runs; an agent program never takes Temperature, Top P, Max tokens,
    Seed, Stop sequences or Reasoning effort. A setting whose support is unknown is sent: if the server refuses the
    request, the error names the setting and where to mark it.

    Without an endpoint picked, the node asks nothing and says so on its card.

    The node asks again only when the prompt, the picture, the instructions, a setting or the endpoint's
    server or model (an agent program's program or model) changes: the last answer is kept with the graph, so opening or running a
    graph again makes no new call. The answer streams in while the card counts its
    characters; stopping the graph ends the call once the graph's stop grace (2 s) is over. A server that cannot be
    reached, an error answer, a missing key and no new text for the endpoint's timeout are
    errors on the node, with the reason; so are an agent program that is not installed, not
    signed in, or silent for the endpoint's timeout. To get the answer in chunks while it arrives, use
    Stream LLM.
    """

    settings = bag(AskLlmSettings)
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
        self.add(
            DICT.as_outlet(
                "data",
                label="Data",
                description="The answer as a dict when a Schema is set and the answer fits it; else empty",
            )
        )
        add_image_inlet(self)

    def post_init(self) -> None:
        self.settings._subscribe(self._on_settings_changed)
        check_settings(self)
        show_image_size(self)
        show_program(self)

    def on_shutdown(self, context: ExecutionContext) -> None:
        """The graph stops: the node lets go of its agent program."""
        release_program(self)

    def on_teardown(self) -> None:
        release_program(self, forget=True)

    def _on_settings_changed(self, name: str, value: Any, old: Any) -> None:
        """Another endpoint or setting asks again at the next run, and is checked now."""
        if name in ANSWER_SETTINGS:
            return  # written by the node from its own answer
        if name == "use_image":
            rebuild_image_inlet(self)
        if name in CHECKED_SETTINGS:
            check_settings(self)
        if name == "endpoint":
            show_program(self)
        self.run_again()

    def worker(self, context: ExecutionContext, prompt: str = "", image: Any = None) -> None:
        prompt = prompt or ""
        if not prompt.strip():
            self._give("", {})
            return None
        name = endpoint_name(self)
        if name is None:
            self._give("", {})
            return None
        try:
            schema = parse_schema(self.settings.schema)
        except SchemaInvalid as exc:
            raise LlmError(str(exc)) from None
        request = request_of(self.settings, prompt, schema, image)
        backend = open_backend(name)
        checked = check_request(backend.endpoint, request)
        key = _answer_key(name, backend.identity, checked.request, schema)
        if getattr(self.store, "answer_key", None) == key:
            # The kept answer: what is left out now is still said, beside the notes of that answer.
            show_features(self, backend.endpoint)
            show(self, list(getattr(self.store, "answer_notes", [])))
            give_answer(
                self,
                dict(getattr(self.store, "answer_usage", {}) or {}),
                str(getattr(self.store, "answer_thinking", "") or ""),
            )
            self._give(getattr(self.store, "answer", ""), dict(getattr(self.store, "answer_data", {}) or {}))
            return None
        try:
            result = call(self, context, name, request, backend=kept_open(self, backend))
        except Cancelled:
            return None
        notes = result_notes(result)
        data: dict[str, Any] = {}
        if schema is not None:
            data, misfit = answer_data(result.text, schema)
            if misfit is not None:
                notes.append(misfit)
                show(self, notes)
        self.store.answer_key = key
        self.store.answer = result.text
        self.store.answer_data = data
        self.store.answer_notes = notes
        self.store.answer_usage = dict(result.usage)
        self.store.answer_thinking = result.thinking
        self._give(result.text, data)
        return None

    def _give(self, text: str, data: dict[str, Any]) -> None:
        self.out("text", text)
        self.out("data", data)


def _answer_key(name: str, identity: tuple[str, ...], request: Any, schema: dict[str, Any] | None) -> str:
    """Return what decides an answer, hashed: the same key gives the kept answer.

    ``schema`` is the node's own: an endpoint that does not enforce it gets it in
    ``request.system`` instead, but the answer is checked against it either way.
    """
    data = [
        name,
        list(identity),
        request.prompt,
        request.system,
        request.temperature,
        request.max_tokens,
        schema,
    ]
    extra = {
        "top_p": request.top_p,
        "seed": request.seed,
        "stop": list(request.stop) if request.stop else None,
        "reasoning_effort": request.reasoning_effort,
        "image": request.image.digest if request.image is not None else None,
    }
    if any(value is not None for value in extra.values()):
        data.append(extra)  # left out while unset, so a kept answer from before these settings holds
    return hashlib.sha256(json.dumps(data).encode("utf-8")).hexdigest()
