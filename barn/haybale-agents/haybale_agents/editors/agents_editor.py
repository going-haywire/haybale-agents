"""AgentsEditor — the agent profiles: made, edited, started and stopped by an admin.

Admin-only, beside the Volumes editor. It writes the per-user profiles file
(``chat.profiles``), never a setting a workspace can override. Starting an agent
opens its chat in the Chat editor, as a sub-tab every session that may see the
agent gets too.
"""

from __future__ import annotations

import logging
import shlex
from typing import TYPE_CHECKING

from nicegui import ui

from haybale_agents.chat.access import Principals, agent_tier, principal_problem, read_principals
from haybale_agents.chat.profiles import (
    LOCKED,
    OPEN,
    SANDBOXED,
    AgentProfile,
    ProfileError,
)
from haybale_agents.chat.signals import ChatChanged, ProfilesChanged, ShowChat
from haybale_agents.chat.volumes import OWN, volume_choices
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.states.chat_state import ChatRefused, ChatState
from haybale_agents.states.chat_view import ChatView
from haywire.api.workbench import (
    AccessTier,
    BaseEditor,
    Reveal,
    SlotName,
    confirm_modal,
    editor,
    hui,
    react_on,
)

if TYPE_CHECKING:
    from nicegui.element import Element

    from haywire.api.workbench import EditorWrapper, SessionContext

logger = logging.getLogger(__name__)

ICON = "smart_toy"

OWN_TOOLS_LABELS = {
    OPEN: "Open: the harness keeps its shell, file and web tools (counts as at least edit)",
    LOCKED: "Locked: the harness's own tools are turned off",
    SANDBOXED: "Sandboxed: the harness runs its tools in its own sandbox",
}

NO_PRINCIPAL_HINT = "No agent principal yet: create one in Accounts (account menu), kind agent."


@editor(
    label="Agents",
    icon=ICON,
    default_slot=SlotName.ACTION,
    requires=AccessTier.ADMIN,
    description="The agents this studio can start, and as whom",
)
class AgentsEditor(BaseEditor):
    """One row per agent profile: what it runs, as which principal, and where it starts.

    *Start* starts the agent and opens its chat in the Chat editor; users whose tier
    reaches the agent's see it there too. An agent counts as its principal's tier,
    and as at least ``edit`` while its harness keeps its own tools. A profile whose
    principal is not in the roster does not start: create the principal in Accounts
    first. An edit of a running agent's profile takes effect when it starts again.
    The header's add button adds a profile.
    """

    def __init__(self, wrapper: EditorWrapper) -> None:
        super().__init__(wrapper)
        self._context: SessionContext | None = None
        self._dialog_host: ui.element | None = None
        self._dialog: ui.dialog | None = None
        self._statuses: dict[str, str] = {}

    def _state(self, context: SessionContext) -> ChatState:
        return context.app_data[ChatState]

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def draw(self, context: SessionContext, container: Element) -> None:
        self._context = context
        state = self._state(context)
        with container:
            with ui.column().classes("w-full h-full gap-0") as root:
                self._dialog_host = root
                try:
                    profiles = state.profiles()
                except ProfileError as exc:
                    with hui.slot_header("Agents", icon=ICON):
                        pass
                    with ui.column().classes("w-full items-center gap-2 p-3"):
                        hui.empty_state(
                            "The profiles file has a problem",
                            icon=ICON,
                            hint=f"{exc}\nFix it by hand; nothing is written while it has an error.",
                        ).mark("agents-file-error")
                        hui.button("Read the file again", icon="refresh", on_click=self.wrapper.redraw).mark(
                            "agents-reread"
                        )
                    return
                with hui.slot_header("Agents", icon=ICON):
                    hui.icon_action(hui.icon.add, tooltip="Add an agent", on_click=self._open_add).mark(
                        "agent-add"
                    )
                principals = read_principals()
                self._statuses = {}
                with (
                    ui.scroll_area()
                    .classes("flex-1 w-full")
                    .props('content-style="width: 100%" content-active-style="width: 100%"')
                ):
                    with ui.column().classes("w-full gap-0 p-1"):
                        if not profiles:
                            hui.empty_state(
                                "No agent profile",
                                icon=ICON,
                                hint=f"Add one with the + button; it is stored in {state.profiles_path}.",
                            ).mark("agents-none")
                        for profile in profiles:
                            self._draw_row(state, profile, principals)

    def _draw_row(self, state: ChatState, profile: AgentProfile, principals: Principals) -> None:
        chat = state.chat(profile.name)
        self._statuses[profile.name] = chat.status if chat is not None else ""
        problem = principal_problem(profile, principals)
        tier = agent_tier(profile, principals)
        with (
            ui.column()
            .classes("w-full gap-0 px-2 py-1 rounded hw-list-item-hover")
            .mark(f"agent-row-{profile.name}")
        ):
            with ui.row().classes("w-full items-center no-wrap gap-1"):
                hui.subject(profile.label).classes("truncate flex-1 min-w-0")
                if tier is not None:
                    hui.tag(tier.value).mark(f"agent-tier-{profile.name}")
                if chat is not None and chat.alive:
                    hui.tag("running", color="positive")
                    hui.icon_action(
                        "stop", tooltip="Stop the agent", on_click=lambda n=profile.name: self._stop(n)
                    ).mark(f"agent-stop-{profile.name}")
                else:
                    start = hui.icon_action(
                        "play_arrow",
                        tooltip=problem or "Start the agent and open its chat",
                        on_click=lambda n=profile.name: self._start(n),
                    ).mark(f"agent-start-{profile.name}")
                    if problem is not None:
                        start.disable()
                if chat is not None:
                    hui.icon_action(
                        "forum", tooltip="Open its chat", on_click=lambda n=profile.name: self._show(n)
                    ).mark(f"agent-chat-{profile.name}")
                hui.icon_action(
                    hui.icon.edit, tooltip="Edit", on_click=lambda p=profile: self._open_edit(p)
                ).mark(f"agent-edit-{profile.name}")
            hui.hint(f"{' '.join(profile.command)} · as {profile.principal}").classes("truncate w-full")
            details = [f"in {profile.volume}", f"own tools {profile.own_tools}"]
            if profile.local_only:
                details.append("local only")
            hui.hint(" · ".join(details)).classes("truncate w-full")
            if problem is not None:
                hui.warning_label(problem).mark(f"agent-problem-{profile.name}")

    # ------------------------------------------------------------------
    # The dialog
    # ------------------------------------------------------------------

    def _new_dialog(self) -> ui.dialog:
        """Return a fresh dialog, deleting the one opened before it."""
        if self._dialog is not None and not self._dialog.is_deleted:
            self._dialog.delete()
        assert self._dialog_host is not None
        with self._dialog_host:
            self._dialog = ui.dialog()
        return self._dialog

    def _open_add(self) -> None:
        self._open_dialog(None)

    def _open_edit(self, profile: AgentProfile) -> None:
        self._open_dialog(profile)

    def _open_dialog(self, profile: AgentProfile | None) -> None:
        if self._context is None:
            return
        new = profile is None
        chat = self._state(self._context).chat(profile.name) if profile is not None else None
        principals = read_principals()
        dialog = self._new_dialog().mark("agent-dialog")
        with dialog, hui.dialog_card("w-[520px] max-w-full"):
            hui.heading("Add an agent" if new else f"Edit {profile.label}")
            if profile is None:
                name = hui.input_field(label="Name (lower case, digits, - or _)").props('autocomplete="off"')
                name.mark("agent-dialog-name")
            else:
                hui.info_row("Name", profile.name, label_width="w-24")
                name = None
            label = hui.input_field(label="Label", value=profile.label if profile else "").mark(
                "agent-dialog-label"
            )
            command = hui.input_field(
                label="Command, as in a shell (e.g. opencode acp)",
                value=shlex.join(profile.command) if profile else "",
            ).props('autocomplete="off"')
            command.mark("agent-dialog-command")
            principal = self._principal_field(profile, principals)
            env = hui.input_field(
                label="Environment variables passed through (names, comma separated)",
                value=", ".join(profile.env) if profile else "",
            ).props('autocomplete="off"')
            env.mark("agent-dialog-env")
            current_volume = profile.volume_key if profile else None
            volume = hui.select_field(
                options=volume_choices(current_volume), value=current_volume or OWN, label="Starts in"
            ).classes("w-full")
            volume.mark("agent-dialog-volume")
            own_tools = hui.select_field(
                options=OWN_TOOLS_LABELS,
                value=profile.own_tools if profile else OPEN,
                label="The harness's own tools",
            ).classes("w-full")
            own_tools.mark("agent-dialog-own-tools")
            local_only = ui.switch(
                "Write from this machine only", value=profile.local_only if profile else True
            ).mark("agent-dialog-local-only")
            if chat is not None and chat.alive:
                hui.hint("The agent is running: changes take effect when it starts again.").mark(
                    "agent-dialog-running"
                )
            error = hui.error_label("").classes("whitespace-pre-line").mark("agent-dialog-error")
            error.set_visibility(False)

            def save() -> None:
                agent_name = profile.name if profile else (name.value if name else "").strip()
                try:
                    parts = tuple(shlex.split(command.value or ""))
                except ValueError as exc:
                    _show(error, f"The command cannot be read: {exc}")
                    return
                written = AgentProfile(
                    name=agent_name,
                    label=(label.value or "").strip() or agent_name,
                    command=parts,
                    principal=str(principal.value or "").strip(),
                    env=tuple(
                        v for v in (s.strip() for s in (env.value or "").replace(" ", ",").split(",")) if v
                    ),
                    volume_key=volume.value or None,
                    own_tools=own_tools.value,
                    local_only=bool(local_only.value),
                )
                self._save(dialog, error, written, new=new)

            with hui.action_row().classes("mt-2"):
                if profile is not None:
                    ui.button("Delete", on_click=lambda: self._confirm_delete(dialog, profile)).props(
                        "flat dense"
                    ).classes("hw-text-danger mr-auto").mark("agent-dialog-delete")
                ui.button("Cancel", on_click=dialog.close).props("flat dense")
                hui.confirm_button("Add" if new else "Save", on_click=save).mark("agent-dialog-save")
        dialog.open()

    def _principal_field(self, profile: AgentProfile | None, principals: Principals) -> ui.element:
        """The principal picker: the roster's agent principals, or a name while authentication is off."""
        current = profile.principal if profile else ""
        if principals is None:
            field = hui.input_field(label="Principal", value=current).props('autocomplete="off"')
            hui.hint("Authentication is off: the principal is checked once it is on.").mark(
                "agent-dialog-auth-off"
            )
            return field.mark("agent-dialog-principal")
        options = {p.name: f"{p.name} ({p.tier.value})" for p in principals}
        if current and current not in options:
            options[current] = f"{current} (not in the roster)"
        if not options:
            hui.hint(NO_PRINCIPAL_HINT).mark("agent-dialog-no-principal")
        return (
            hui.select_field(options=options, value=current or None, label="Principal")
            .classes("w-full")
            .mark("agent-dialog-principal")
        )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _principal(self) -> str | None:
        return self._context.principal if self._context is not None else None

    def _save(self, dialog: ui.dialog, error: ui.label, profile: AgentProfile, *, new: bool) -> None:
        if self._context is None or not self._context.can_admin():
            _show(error, "Changing agents needs admin access.")
            return
        try:
            self._state(self._context).save_profile(profile, new=new)
        except ProfileError as exc:
            _show(error, str(exc))
            return
        dialog.close()
        self.wrapper.redraw()

    def _confirm_delete(self, dialog: ui.dialog, profile: AgentProfile) -> None:
        def delete() -> None:
            if self._context is None or not self._context.can_admin():
                return
            try:
                self._state(self._context).delete_profile(profile.name)
            except ProfileError as exc:
                ui.notify(str(exc), type="warning")
                return
            dialog.close()
            self.wrapper.redraw()

        confirm_modal(
            title=f"Delete the agent {profile.label}?",
            message="Its chat closes for everyone; its volume and the folder stay.",
            confirm_label="Delete",
            danger=True,
            on_confirm=delete,
        )

    def _start(self, name: str) -> None:
        if self._context is None or not self._context.can_admin():
            return
        try:
            self._state(self._context).start(name, by=self._principal())
        except (ProfileError, ChatRefused) as exc:
            ui.notify(str(exc), type="warning")
            self.wrapper.redraw()
            return
        self._show(name)
        self.wrapper.redraw()

    def _stop(self, name: str) -> None:
        if self._context is not None and self._context.can_admin():
            self._state(self._context).stop(name)

    def _show(self, name: str) -> None:
        """Open the Chat editor on chat ``name`` in this session."""
        context = self._context
        if context is None:
            return
        try:
            context.data[ChatView].selected = name
        except KeyError:
            pass
        context.session.publish(Reveal(editor=ChatEditor))
        context.session.publish(ShowChat(chat_id=name))

    # ------------------------------------------------------------------
    # Live sync
    # ------------------------------------------------------------------

    @react_on(ChatChanged)
    def _on_chat_changed(self, context: SessionContext, signal: ChatChanged) -> None:
        """Redraw when an agent started or stopped; streamed text does not."""
        chat = self._state(context).chat(signal.chat_id)
        status = chat.status if chat is not None else ""
        if self._statuses.get(signal.chat_id, "") != status:
            self.wrapper.redraw()

    @react_on(ProfilesChanged)
    def _on_profiles_changed(self, context: SessionContext, signal: ProfilesChanged) -> None:
        self.wrapper.redraw()

    def cleanup(self) -> None:
        self._context = None
        self._dialog = None
        self._dialog_host = None


def _show(error: ui.label, message: str) -> None:
    error.set_text(message)
    error.set_visibility(True)
