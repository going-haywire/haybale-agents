"""The Agents editor's *LLM endpoints* section: rows, the *Add* wizard, the dialogs and *Try*.

A part of ``AgentsEditor``, in a file of its own: endpoints have no chat, no principal
and no conversations, so nothing here touches the agent rows.

*Add* is a wizard. Its first step picks the kind: a **server** (an OpenAI-compatible
API) goes straight to its form; an **agent program** lists the programs Haywire has a
recipe for, found on this machine as *Add an agent* finds them (``chat.harnesses``), and
picking one opens its form. That form starts the program once, with no prompt, to offer
the models it has as a menu (``LlmState.probe_agent``). *Edit* opens a row's form directly.

Both forms end with the endpoint's *Features* (``editors.features_block``): filled from the
agent's start, or from the server's own API once the model is set (``LlmState.detect_features``),
and corrected by the owner. Each row shows them in one line.
"""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Callable
from typing import TYPE_CHECKING

from nicegui import background_tasks, ui

from haybale_agents.chat.harnesses import FOUND, HARNESSES, MISSING, Finding, find_harnesses
from haybale_agents.chat.profiles import AgentProfile, ProfileError
from haybale_agents.chat.recipes import RECIPES
from haybale_agents.chat.session import ModelChoice
from haybale_agents.editors.features_block import FeaturesBlock
from haybale_agents.editors.scroll import filling_scroll_area
from haybale_agents.llm.backend import LlmError
from haybale_agents.llm.capabilities import FEATURES
from haybale_agents.llm.endpoints import DEFAULT_TIMEOUT_S, LlmEndpoint
from haybale_agents.states.llm_state import LlmState
from haywire.api.workbench import confirm_modal, hui

if TYPE_CHECKING:
    from haybale_agents.editors.agents_editor import AgentsEditor

ENDPOINT_ICON = "hub"

ENDPOINTS_HINT = (
    "What answers the Ask LLM and Stream LLM nodes: an OpenAI-compatible server (Ollama, "
    "llama-server, LM Studio, a hosted API) or an agent program on your subscription "
    "(Claude Code, Codex, …). No tools, no studio access."
)

SERVER_HINT = (
    "An OpenAI-compatible server and a model on it: Ollama, llama-server, LM Studio or a hosted API."
)

AGENT_HINT = (
    "A program Haywire has a recipe for, so your subscription answers the nodes. Each call starts "
    "it sandboxed, with no MCP servers and its own tools off, sends the prompt and stops it again; "
    "your own settings for the program (instructions, memory) stay out where its recipe can keep "
    "them out."
)

KEY_HINT = (
    "The key is read from this variable of the studio's environment at each call; it is never "
    "written to the file, and no agent may be given it. Leave it empty for a server that needs no key."
)

DEFAULT_MODEL = ""
"""The model menu's value for the agent's own default."""


class EndpointsSection:
    """Draws the endpoints below the agents, and handles their wizard and dialogs."""

    def __init__(self, editor: AgentsEditor) -> None:
        self.editor = editor
        self._trying: set[str] = set()
        """The endpoints whose *Try* runs now."""
        self._search: asyncio.Task[None] | None = None
        self._probe: asyncio.Task[None] | None = None
        self._detect: asyncio.Task[None] | None = None

    def _state(self) -> LlmState | None:
        context = self.editor._context
        return context.app_data[LlmState] if context is not None else None

    def _admin(self) -> bool:
        context = self.editor._context
        return context is not None and context.can_admin()

    # ------------------------------------------------------------------
    # Rows
    # ------------------------------------------------------------------

    def draw(self, endpoints: list[LlmEndpoint]) -> None:
        """The section's header bar, as an editor's, then its rows in a scroll area of their own."""
        with hui.slot_header("LLM endpoints", icon=ENDPOINT_ICON) as header:
            header.mark("endpoints-header")
            hui.icon_action(hui.icon.add, tooltip="Add an LLM endpoint", on_click=self._open_add).mark(
                "endpoint-add"
            )
        with filling_scroll_area(), ui.column().classes("w-full gap-0 p-1"):
            if not endpoints:
                hui.hint(ENDPOINTS_HINT).classes("w-full px-2").mark("endpoints-none")
            for endpoint in endpoints:
                self._draw_row(endpoint)

    def _draw_row(self, endpoint: LlmEndpoint) -> None:
        name = endpoint.name
        with (
            ui.column()
            .classes("w-full gap-0 px-2 py-1 rounded hw-list-item-hover")
            .mark(f"endpoint-row-{name}")
        ):
            with ui.row().classes("w-full items-center no-wrap gap-1"):
                hui.subject(endpoint.label).classes("truncate flex-1 min-w-0")
                if endpoint.is_agent:
                    hui.tag("agent program").mark(f"endpoint-where-{name}")
                else:
                    hui.tag("this machine" if endpoint.local else "network").mark(f"endpoint-where-{name}")
                hui.icon_action(
                    "network_check",
                    tooltip=(
                        "Try it: start the program and open a session, with no prompt (costs no tokens)"
                        if endpoint.is_agent
                        else "Try it: ask the server for its models (costs no tokens)"
                    ),
                    on_click=lambda e=endpoint: self._try(e),
                ).mark(f"endpoint-try-{name}")
                hui.icon_action(
                    hui.icon.edit, tooltip="Edit", on_click=lambda e=endpoint: self._open_dialog(e)
                ).mark(f"endpoint-edit-{name}")
            hui.hint(about_text(endpoint)).classes("truncate w-full font-mono").mark(
                f"endpoint-about-{name}"
            )
            hui.hint(details_text(endpoint)).classes("truncate w-full")
            hui.hint(features_text(endpoint)).classes("truncate w-full").mark(f"endpoint-features-{name}")

    def _try(self, endpoint: LlmEndpoint) -> None:
        """Try the endpoint off the UI; its outcome shows as a notification, not in the row."""
        state = self._state()
        if state is None or not self._admin() or endpoint.name in self._trying:
            return
        self._trying.add(endpoint.name)
        client = ui.context.client
        ui.notify(f"Trying {endpoint.label} …", type="ongoing", timeout=2000)

        async def run() -> None:
            try:
                text, worked = await state.try_endpoint(endpoint), True
            except LlmError as exc:
                text, worked = str(exc), False
            finally:
                self._trying.discard(endpoint.name)
            if client.id not in client.instances:
                return  # the page is gone
            with client:
                ui.notify(
                    f"{endpoint.label}: {text}",
                    type="positive" if worked else "warning",
                    multi_line=True,
                    close_button=not worked,
                    timeout=5000 if worked else 0,
                )

        background_tasks.create(run(), name=f"haybale-agents try {endpoint.name}")

    # ------------------------------------------------------------------
    # The wizard
    # ------------------------------------------------------------------

    def _open_add(self) -> None:
        """Open *Add an LLM endpoint* on its first step: the kind."""
        if self.editor._context is None or not self._admin():
            return
        self.cancel_tasks()
        dialog = self.editor._new_dialog().mark("endpoint-dialog")
        with dialog, hui.dialog_card("w-[600px] max-w-full"):
            body = ui.column().classes("w-full gap-2")
        dialog.on_value_change(lambda e: None if e.value else self.cancel_tasks())
        self._draw_kinds(dialog, body)
        dialog.open()

    def _open_dialog(self, endpoint: LlmEndpoint) -> None:
        """Open ``endpoint``'s form."""
        if self.editor._context is None:
            return
        self.cancel_tasks()
        dialog = self.editor._new_dialog().mark("endpoint-dialog")
        with dialog, hui.dialog_card("w-[560px] max-w-full"):
            body = ui.column().classes("w-full gap-2")
        dialog.on_value_change(lambda e: None if e.value else self.cancel_tasks())
        if endpoint.is_agent:
            self._draw_agent_form(dialog, body, endpoint, new=False)
        else:
            self._draw_server_form(dialog, body, endpoint, new=False)
        dialog.open()

    def cancel_tasks(self) -> None:
        """Stop a running program search or model read."""
        for task in (self._search, self._probe, self._detect):
            if task is not None and not task.done():
                task.cancel()
        self._search = None
        self._probe = None
        self._detect = None

    def _draw_kinds(self, dialog: ui.dialog, body: ui.element) -> None:
        """Step 1: a server, or an agent program."""
        from haybale_agents.editors.agents_editor import _pick_affordance, _program_block, _program_head

        self.cancel_tasks()
        body.clear()
        with body:
            hui.heading("Add an LLM endpoint")
            hui.hint("What answers the nodes?").classes("w-full")
            server = _program_block(clickable=True).mark("endpoint-kind-server")
            server.on("click", lambda _e=None: self._draw_server_form(dialog, body, None, new=True))
            with server:
                with _program_head("Server", "OpenAI-compatible API"):
                    _pick_affordance("URL and model")
                hui.hint(SERVER_HINT).classes("w-full")
            agent = _program_block(clickable=True).mark("endpoint-kind-agent")
            agent.on("click", lambda _e=None: self._draw_programs(dialog, body))
            with agent:
                with _program_head("Agent program", "your subscription"):
                    _pick_affordance("Program and model")
                hui.hint(AGENT_HINT).classes("w-full")
            with hui.action_row().classes("mt-2"):
                ui.button("Cancel", on_click=dialog.close).props("flat dense").mark("endpoint-dialog-cancel")

    def _back(
        self, dialog: ui.dialog, body: ui.element, to: Callable[[ui.dialog, ui.element], None]
    ) -> None:
        hui.icon_action("arrow_back", tooltip="Back", on_click=lambda: to(dialog, body)).mark(
            "endpoint-dialog-back"
        )

    def _draw_programs(self, dialog: ui.dialog, body: ui.element) -> None:
        """Step 2 for an agent program: the programs Haywire has a recipe for, searched for now."""
        from haybale_agents.editors.agents_editor import SEARCH_HINT, _draw_checking

        self.cancel_tasks()
        body.clear()
        rows: dict[str, ui.element] = {}
        with body:
            with ui.row().classes("w-full items-center no-wrap gap-1"):
                self._back(dialog, body, self._draw_kinds)
                hui.heading("Add an agent program").classes("flex-1")
            with ui.column().classes("w-full gap-2 overflow-auto").style("max-height: 60vh"):
                for harness in HARNESSES:
                    rows[harness.id] = (
                        ui.column().classes("w-full gap-0").mark(f"endpoint-program-{harness.id}")
                    )
                    with rows[harness.id]:
                        _draw_checking(harness)
            hui.hint(SEARCH_HINT).classes("w-full")
            with hui.action_row().classes("mt-2"):
                ui.button("Cancel", on_click=dialog.close).props("flat dense")

        def found(finding: Finding) -> None:
            row = rows.get(finding.harness.id)
            if row is None or row.is_deleted:
                return
            row.clear()
            with row:
                self._draw_finding(dialog, body, finding)

        self._search = background_tasks.create(
            find_harnesses(found), name="haybale-agents find endpoint programs"
        )

    def _draw_finding(self, dialog: ui.dialog, body: ui.element, finding: Finding) -> None:
        from haybale_agents.editors.agents_editor import (
            NOT_READY_TAG,
            STATE_TAGS,
            _pick_affordance,
            _program_block,
            _program_head,
            _warning,
            summary_text,
        )

        harness = finding.harness
        pid = harness.id
        block = _program_block(clickable=finding.ready)
        if finding.ready:
            block.on("click", lambda _e=None: self._pick(dialog, body, finding))
        with block.mark(f"endpoint-pick-{pid}" if finding.ready else f"endpoint-line-{pid}"):
            with _program_head(harness.label, summary_text(finding)):
                if finding.ready:
                    _pick_affordance("Model")
                else:
                    text, color = (
                        NOT_READY_TAG
                        if finding.state == FOUND
                        else STATE_TAGS.get(finding.state, (finding.state, "grey"))
                    )
                    hui.tag(text, color=color).classes("shrink-0")
            if finding.state == MISSING:
                hui.hint(f"{harness.executable} is not on the studio's PATH").classes("w-full")
            elif not finding.ready and finding.why_not_ready:
                _warning(finding.why_not_ready)

    def _pick(self, dialog: ui.dialog, body: ui.element, finding: Finding) -> None:
        """Open the form of a new agent program endpoint for ``finding``'s program."""
        state = self._state()
        taken: set[str] = set()
        if state is not None:
            try:
                taken = {e.name for e in state.endpoints()} | {p.name for p in self.editor_profiles()}
            except ProfileError:
                pass
        name = free_name(finding.harness.id, taken)
        proposal = LlmEndpoint(
            name=name, label=finding.harness.label, program=finding.harness.id, env=finding.keys_set
        )
        self._draw_agent_form(dialog, body, proposal, new=True)

    def editor_profiles(self) -> list[AgentProfile]:
        """Return the chat agents' profiles: their names are taken too."""
        context = self.editor._context
        if context is None:
            return []
        return self.editor._state(context).profiles()

    # ------------------------------------------------------------------
    # The forms
    # ------------------------------------------------------------------

    def _draw_server_form(
        self, dialog: ui.dialog, body: ui.element, endpoint: LlmEndpoint | None, *, new: bool
    ) -> None:
        self.cancel_tasks()
        body.clear()
        with body:
            with ui.row().classes("w-full items-center no-wrap gap-1"):
                if new:
                    self._back(dialog, body, self._draw_kinds)
                hui.heading("Add a server" if new else f"Edit {endpoint.label if endpoint else ''}")
            hui.hint(SERVER_HINT)
            name = self._name_field(endpoint, new=new)
            label = hui.input_field(label="Label", value=endpoint.label if endpoint else "").mark(
                "endpoint-dialog-label"
            )
            base_url = hui.input_field(
                label="Base URL (e.g. http://localhost:11434/v1)",
                value=endpoint.base_url if endpoint else "",
            ).props('autocomplete="off"')
            base_url.mark("endpoint-dialog-url")
            model = hui.input_field(
                label="Model (e.g. qwen3:8b)", value=endpoint.model if endpoint else ""
            ).props('autocomplete="off"')
            model.mark("endpoint-dialog-model")
            key_env = hui.input_field(
                label="Key variable (e.g. OPENAI_API_KEY)",
                value=(endpoint.key_env or "") if endpoint else "",
            ).props('autocomplete="off"')
            key_env.mark("endpoint-dialog-key-env")
            hui.hint(KEY_HINT)
            timeout = self._timeout_field(endpoint, "Timeout: seconds without new text")
            features = FeaturesBlock(
                endpoint if endpoint is not None else LlmEndpoint(name="", label=""), agent=False
            )
            error = self._error_label()
            read_for: list[tuple[str, str]] = [(endpoint.base_url, endpoint.model) if endpoint else ("", "")]

            def read_features(force: bool = False) -> None:
                state = self._state()
                url, model_name = (base_url.value or "").strip().rstrip("/"), (model.value or "").strip()
                if state is None or not self._admin() or not url or not model_name:
                    return
                if not force and read_for[0] == (url, model_name):
                    return
                read_for[0] = (url, model_name)
                if self._detect is not None and not self._detect.done():
                    self._detect.cancel()
                features.say(f"Reading what {model_name} supports …")
                probe_with = LlmEndpoint(
                    name=_name_of(name, endpoint) or "new",
                    label="",
                    base_url=url,
                    model=model_name,
                    key_env=(key_env.value or "").strip() or None,
                )

                async def run() -> None:
                    detection = await state.detect_features(probe_with)
                    if not features.source.is_deleted:
                        features.detected(detection)

                self._detect = background_tasks.create(run(), name="haybale-agents features")

            base_url.on("blur", lambda: read_features())
            model.on("blur", lambda: read_features())
            if features.again is not None:
                features.again.on("click", lambda: read_features(force=True))

            def save() -> None:
                seconds = _seconds(timeout, error)
                if seconds is None:
                    return
                endpoint_name = _name_of(name, endpoint)
                values, owner = features.result()
                written = LlmEndpoint(
                    name=endpoint_name,
                    label=(label.value or "").strip() or endpoint_name,
                    base_url=(base_url.value or "").strip(),
                    model=(model.value or "").strip(),
                    key_env=(key_env.value or "").strip() or None,
                    timeout_s=seconds,
                    features=values,
                    owner=owner,
                )
                self._save(dialog, error, written, new=new)

            self._actions(dialog, endpoint, save, new=new)

    def _draw_agent_form(
        self, dialog: ui.dialog, body: ui.element, endpoint: LlmEndpoint, *, new: bool
    ) -> None:
        """Name, label, model (a menu read from the program), then path, variables and timeout."""
        self.cancel_tasks()
        body.clear()
        recipe = RECIPES.get(endpoint.program or "")
        program_label = recipe.label if recipe is not None else str(endpoint.program)
        with body:
            with ui.row().classes("w-full items-center no-wrap gap-1"):
                if new:
                    self._back(dialog, body, self._draw_programs)
                hui.heading(f"Add {program_label}" if new else f"Edit {endpoint.label}")
            hui.hint(AGENT_HINT)
            name = self._name_field(endpoint if not new else None, new=new, value=endpoint.name)
            hui.info_row("Program", program_label, label_width="w-24").mark("endpoint-dialog-program")
            label = hui.input_field(label="Label", value=endpoint.label).mark("endpoint-dialog-label")
            with ui.row().classes("w-full items-center no-wrap gap-1"):
                model = (
                    hui.select_field(
                        options={
                            DEFAULT_MODEL: "its default",
                            **({endpoint.model: endpoint.model} if endpoint.model else {}),
                        },
                        value=endpoint.model,
                        label="Model",
                        new_value_mode="add-unique",
                    )
                    .classes("flex-1")
                    .mark("endpoint-dialog-model")
                )
                again = hui.icon_action(
                    hui.icon.refresh, tooltip="Read the models again", on_click=lambda: read_models()
                ).mark("endpoint-dialog-models-again")
            models_line = hui.hint("").classes("w-full").mark("endpoint-dialog-models")
            with hui.expansion_section("Path, environment and timeout", default_open=False):
                path = hui.input_field(
                    label="Path, when installed outside PATH (absolute)", value=endpoint.path or ""
                ).props('autocomplete="off"')
                path.mark("endpoint-dialog-path")
                env = hui.input_field(
                    label="Variables passed from the studio (comma separated)", value=", ".join(endpoint.env)
                ).props('autocomplete="off"')
                env.mark("endpoint-dialog-env")
                timeout = self._timeout_field(endpoint, "Timeout: seconds without a word from the agent")
            features = FeaturesBlock(endpoint, agent=True, read_again=False)
            error = self._error_label()

            def current(model_value: str = "") -> LlmEndpoint:
                endpoint_name = _name_of(name, endpoint)
                return LlmEndpoint(
                    name=endpoint_name or endpoint.name,
                    label=(label.value or "").strip() or endpoint_name,
                    model=model_value,
                    timeout_s=endpoint.timeout_s,
                    program=endpoint.program,
                    path=(path.value or "").strip() or None,
                    env=tuple(part.strip() for part in (env.value or "").split(",") if part.strip()),
                )

            def read_models() -> None:
                state = self._state()
                if state is None or not self._admin():
                    return
                if self._probe is not None and not self._probe.done():
                    self._probe.cancel()
                models_line.set_text(f"Starting {program_label} to read its models …")
                models_line.style("color: inherit;")
                again.disable()
                probe_with = current()

                async def run() -> None:
                    try:
                        probe = await state.probe_agent(probe_with)
                    except LlmError as exc:
                        if not models_line.is_deleted:
                            models_line.set_text(f"Could not read the models: {exc}")
                            models_line.style("color: var(--hw-warning) !important;")
                        return
                    finally:
                        if not again.is_deleted:
                            again.enable()
                    if model.is_deleted:
                        return
                    _offer_models(model, probe.models)
                    features.detected(probe.features)
                    line = f"{probe.agent}: "
                    line += models_text(probe.models)
                    if not probe.checked:
                        line += f" The recipe is not checked with this version ({probe.checked_text})."
                    models_line.set_text(line)

                self._probe = background_tasks.create(run(), name=f"haybale-agents models {endpoint.name}")

            def save() -> None:
                seconds = _seconds(timeout, error)
                if seconds is None:
                    return
                values, owner = features.result()
                written = dataclasses.replace(
                    current(str(model.value or "").strip()), timeout_s=seconds, features=values, owner=owner
                )
                self._save(dialog, error, written, new=new)

            self._actions(dialog, endpoint if not new else None, save, new=new)
        read_models()

    def _name_field(self, endpoint: LlmEndpoint | None, *, new: bool, value: str = "") -> ui.input | None:
        if new:
            name = hui.input_field(
                label="Name (lower case, digits, - or _): graphs use it", value=value
            ).props('autocomplete="off"')
            name.mark("endpoint-dialog-name")
            return name
        assert endpoint is not None
        hui.info_row("Name", endpoint.name, label_width="w-24")
        return None

    def _timeout_field(self, endpoint: LlmEndpoint | None, label: str) -> ui.input:
        timeout = hui.input_field(
            label=label, value=f"{endpoint.timeout_s if endpoint else DEFAULT_TIMEOUT_S:g}"
        ).props('autocomplete="off"')
        timeout.mark("endpoint-dialog-timeout")
        return timeout

    def _error_label(self) -> ui.label:
        error = hui.error_label("").classes("whitespace-pre-line").mark("endpoint-dialog-error")
        error.set_visibility(False)
        return error

    def _actions(
        self, dialog: ui.dialog, endpoint: LlmEndpoint | None, save: Callable[[], None], *, new: bool
    ) -> None:
        with hui.action_row().classes("mt-2"):
            if endpoint is not None:
                ui.button("Delete", on_click=lambda: self._confirm_delete(dialog, endpoint)).props(
                    "flat dense"
                ).classes("hw-text-danger mr-auto").mark("endpoint-dialog-delete")
            ui.button("Cancel", on_click=dialog.close).props("flat dense")
            hui.confirm_button("Add" if new else "Save", on_click=save).mark("endpoint-dialog-save")

    def _save(self, dialog: ui.dialog, error: ui.label, endpoint: LlmEndpoint, *, new: bool) -> None:
        state = self._state()
        if state is None or not self._admin():
            _show(error, "Changing LLM endpoints needs admin access.")
            return
        try:
            state.save_endpoint(endpoint, new=new)
        except ProfileError as exc:
            _show(error, str(exc))
            return
        self.cancel_tasks()
        if not dialog.is_deleted:
            dialog.close()
        self.editor.wrapper.redraw()

    def _confirm_delete(self, dialog: ui.dialog, endpoint: LlmEndpoint) -> None:
        """Ask before deleting ``endpoint``; the dialog goes first (see ``AgentsEditor._confirm_delete``)."""
        client = dialog.client
        self.cancel_tasks()
        if not dialog.is_deleted:
            dialog.delete()

        def delete() -> None:
            state = self._state()
            if state is None or not self._admin():
                return
            try:
                state.delete_endpoint(endpoint.name)
            except ProfileError as exc:
                ui.notify(str(exc), type="warning")
                return
            self.editor.wrapper.redraw()

        with client.layout:
            confirm_modal(
                title=f"Delete the LLM endpoint {endpoint.label}?",
                message=(
                    f"Nodes that name {endpoint.name!r} show a missing endpoint until one of that "
                    "name is added again."
                ),
                confirm_label="Delete",
                danger=True,
                on_confirm=delete,
            )


def about_text(endpoint: LlmEndpoint) -> str:
    """Return a row's first line: the model and where it runs."""
    if endpoint.is_agent:
        recipe = RECIPES.get(endpoint.program or "")
        program = recipe.label if recipe is not None else str(endpoint.program)
        return f"{endpoint.model or 'its default model'} · {program}"
    return f"{endpoint.model} · {endpoint.base_url}"


def details_text(endpoint: LlmEndpoint) -> str:
    """Return a row's second line: the name, the key or variables, and the timeout."""
    if endpoint.is_agent:
        passes = f"passes {', '.join(endpoint.env)}" if endpoint.env else "sandboxed"
        return f"{endpoint.name} · {passes} · timeout {endpoint.timeout_s:g} s"
    key = f"key from ${endpoint.key_env}" if endpoint.key_env else "no key"
    return f"{endpoint.name} · {key} · timeout {endpoint.timeout_s:g} s"


def features_text(endpoint: LlmEndpoint) -> str:
    """Return a row's third line: what the endpoint supports, what not, and how many are unknown."""
    supported = [f.label for f in FEATURES if endpoint.supports(f.key) is True]
    not_supported = [f.label for f in FEATURES if endpoint.supports(f.key) is False]
    unknown = len(FEATURES) - len(supported) - len(not_supported)
    parts = []
    if supported:
        parts.append(f"Supported: {', '.join(supported)}")
    if not_supported:
        parts.append(f"Not supported: {', '.join(not_supported)}")
    if unknown:
        parts.append(f"{unknown} unknown" if parts else "Features: all unknown")
    return " · ".join(parts)


def models_text(models: ModelChoice | None) -> str:
    """Return what the model menu offers, in words."""
    if models is None:
        return "it offers no model choice; type a model it knows, or keep its default."
    return f"{len(models.choices)} models to choose from; its default is {models.label(models.current)}."


def free_name(base: str, taken: set[str]) -> str:
    """Return ``base``, or ``base-2``, ``base-3`` … when it is taken."""
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def _offer_models(select: ui.select, models: ModelChoice | None) -> None:
    """Put the agent's models into the menu, keeping a value typed or saved before."""
    options: dict[str, str] = {DEFAULT_MODEL: "its default"}
    if models is not None:
        options[DEFAULT_MODEL] = f"its default ({models.label(models.current)})"
        options.update(dict(models.choices))
    value = str(select.value or "")
    if value and value not in options:
        options[value] = value
    select.set_options(options, value=value)


def _name_of(name: ui.input | None, endpoint: LlmEndpoint | None) -> str:
    if name is not None:
        return (name.value or "").strip()
    return endpoint.name if endpoint is not None else ""


def _seconds(timeout: ui.input, error: ui.label) -> float | None:
    try:
        return float((timeout.value or "").strip() or DEFAULT_TIMEOUT_S)
    except ValueError:
        _show(error, "The timeout must be a number of seconds.")
        return None


def _show(error: ui.label, message: str) -> None:
    error.set_text(message)
    error.set_visibility(True)
