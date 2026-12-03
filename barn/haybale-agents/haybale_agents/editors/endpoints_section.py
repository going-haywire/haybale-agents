"""The Agents editor's *LLM endpoints* section: rows, the endpoint dialog and *Try*.

A part of ``AgentsEditor``, in a file of its own: endpoints have no chat, no principal
and no conversations, so nothing here touches the agent rows.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nicegui import background_tasks, ui

from haybale_agents.chat.profiles import ProfileError
from haybale_agents.llm.backend import LlmError
from haybale_agents.llm.endpoints import DEFAULT_TIMEOUT_S, LlmEndpoint
from haybale_agents.states.llm_state import LlmState
from haywire.api.workbench import confirm_modal, hui

if TYPE_CHECKING:
    from haybale_agents.editors.agents_editor import AgentsEditor

ENDPOINT_ICON = "hub"

ENDPOINTS_HINT = (
    "An OpenAI-compatible server and a model on it, for the Ask LLM and Stream LLM nodes: "
    "Ollama, llama-server, LM Studio or a hosted API. No tools, no studio access."
)

KEY_HINT = (
    "The key is read from this variable of the studio's environment at each call; it is never "
    "written to the file, and no agent may be given it. Leave it empty for a server that needs no key."
)


class EndpointsSection:
    """Draws the endpoints below the agents, and handles their dialog."""

    def __init__(self, editor: AgentsEditor) -> None:
        self.editor = editor
        self._tries: dict[str, tuple[str, bool]] = {}
        """The last *Try* per endpoint: its outcome in words, and whether it worked."""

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
        names = {endpoint.name for endpoint in endpoints}
        for name in list(self._tries):
            if name not in names:
                del self._tries[name]
        with (
            ui.scroll_area()
            .classes("flex-1 w-full min-h-0")
            .props('content-style="width: 100%" content-active-style="width: 100%"'),
            ui.column().classes("w-full gap-0 p-1"),
        ):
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
                hui.tag("this machine" if endpoint.local else "network").mark(f"endpoint-where-{name}")
                hui.icon_action(
                    "network_check",
                    tooltip="Try it: ask the server for its models (costs no tokens)",
                    on_click=lambda e=endpoint: self._try(e),
                ).mark(f"endpoint-try-{name}")
                hui.icon_action(
                    hui.icon.edit, tooltip="Edit", on_click=lambda e=endpoint: self._open_dialog(e)
                ).mark(f"endpoint-edit-{name}")
            hui.hint(f"{endpoint.model} · {endpoint.base_url}").classes("truncate w-full font-mono")
            key = f"key from ${endpoint.key_env}" if endpoint.key_env else "no key"
            hui.hint(f"{name} · {key} · timeout {endpoint.timeout_s:g} s").classes("truncate w-full")
            outcome = self._tries.get(name)
            if outcome is not None:
                text, worked = outcome
                line = hui.hint(text).classes("w-full").mark(f"endpoint-tried-{name}")
                if not worked:
                    line.style("color: var(--hw-warning) !important;")

    def _try(self, endpoint: LlmEndpoint) -> None:
        """Ask the server for its models, off the UI; the row shows the outcome."""
        state = self._state()
        if state is None or not self._admin():
            return
        self._tries[endpoint.name] = ("trying …", True)
        self.editor.wrapper.redraw()

        async def run() -> None:
            try:
                outcome = (await state.try_endpoint(endpoint), True)
            except LlmError as exc:
                outcome = (str(exc), False)
            self._tries[endpoint.name] = outcome
            self.editor.wrapper.redraw()

        background_tasks.create(run(), name=f"haybale-agents try {endpoint.name}")

    # ------------------------------------------------------------------
    # The dialog
    # ------------------------------------------------------------------

    def _open_add(self) -> None:
        self._open_dialog(None)

    def _open_dialog(self, endpoint: LlmEndpoint | None) -> None:
        if self.editor._context is None:
            return
        new = endpoint is None
        dialog = self.editor._new_dialog().mark("endpoint-dialog")
        with dialog, hui.dialog_card("w-[520px] max-w-full"):
            hui.heading("Add an LLM endpoint" if new else f"Edit {endpoint.label if endpoint else ''}")
            hui.hint(ENDPOINTS_HINT)
            if new:
                name = hui.input_field(label="Name (lower case, digits, - or _): graphs use it").props(
                    'autocomplete="off"'
                )
                name.mark("endpoint-dialog-name")
            else:
                assert endpoint is not None
                hui.info_row("Name", endpoint.name, label_width="w-24")
                name = None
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
            timeout = hui.input_field(
                label="Timeout: seconds without new text",
                value=f"{endpoint.timeout_s if endpoint else DEFAULT_TIMEOUT_S:g}",
            ).props('autocomplete="off"')
            timeout.mark("endpoint-dialog-timeout")
            error = hui.error_label("").classes("whitespace-pre-line").mark("endpoint-dialog-error")
            error.set_visibility(False)

            def save() -> None:
                endpoint_name = (
                    (name.value or "").strip() if name is not None else endpoint.name if endpoint else ""
                )
                try:
                    seconds = float((timeout.value or "").strip() or DEFAULT_TIMEOUT_S)
                except ValueError:
                    _show(error, "The timeout must be a number of seconds.")
                    return
                written = LlmEndpoint(
                    name=endpoint_name,
                    label=(label.value or "").strip() or endpoint_name,
                    base_url=(base_url.value or "").strip(),
                    model=(model.value or "").strip(),
                    key_env=(key_env.value or "").strip() or None,
                    timeout_s=seconds,
                )
                self._save(dialog, error, written, new=new)

            with hui.action_row().classes("mt-2"):
                if endpoint is not None:
                    ui.button("Delete", on_click=lambda: self._confirm_delete(dialog, endpoint)).props(
                        "flat dense"
                    ).classes("hw-text-danger mr-auto").mark("endpoint-dialog-delete")
                ui.button("Cancel", on_click=dialog.close).props("flat dense")
                hui.confirm_button("Add" if new else "Save", on_click=save).mark("endpoint-dialog-save")
        dialog.open()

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
        self._tries.pop(endpoint.name, None)
        if not dialog.is_deleted:
            dialog.close()
        self.editor.wrapper.redraw()

    def _confirm_delete(self, dialog: ui.dialog, endpoint: LlmEndpoint) -> None:
        """Ask before deleting ``endpoint``; the dialog goes first (see ``AgentsEditor._confirm_delete``)."""
        client = dialog.client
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


def _show(error: ui.label, message: str) -> None:
    error.set_text(message)
    error.set_visibility(True)
