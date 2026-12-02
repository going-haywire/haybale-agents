"""AgentsEditor — the agent profiles: made, edited, started and stopped by an admin.

Admin-only, beside the Volumes editor. It writes the per-user profiles file
(``chat.profiles``), never a setting a workspace can override. Starting an agent
opens its chat in the Chat editor, as a sub-tab every session that may see the
agent gets too. *Find agents* (``chat.harnesses``) lists the harnesses on this
machine and fills in a new profile from one; it installs nothing.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shlex
from typing import TYPE_CHECKING

from nicegui import background_tasks, ui

from haybale_agents.chat.access import Principals, agent_tier, principal_problem, read_principals, tier_text
from haybale_agents.chat.harnesses import (
    FAILED,
    FOUND,
    HARNESSES,
    MISSING,
    NOT_RUN,
    SLOW,
    Finding,
    Harness,
    find_harnesses,
)
from haybale_agents.chat.profiles import (
    LOCAL_MODEL,
    LOCKED,
    OPEN,
    PROVIDER_MODEL,
    AgentProfile,
    ProfileError,
    own_folder,
)
from haybale_agents.chat.recipes import RECIPES, folder_settings_in, own_tools_text, tools_text
from haybale_agents.chat.signals import ChatChanged, ConversationsChanged, ProfilesChanged, ShowChat
from haybale_agents.chat.volumes import OWN, folder_volume, make_folder_volume, volume_choices
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.editors.conversation_list import ConversationsSection
from haybale_agents.editors.endpoints_section import EndpointsSection
from haybale_agents.editors.guide_editor import open_guide
from haybale_agents.editors.row_menu import on_open, row_menu
from haybale_agents.states.chat_state import ChatRefused, ChatState
from haybale_agents.states.chat_view import ChatView
from haybale_agents.states.llm_state import LlmState
from haywire.api import VolumeError, volume_location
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

    from haybale_agents.chat.session import Chat

    from haywire.api.workbench import EditorWrapper, SessionContext

logger = logging.getLogger(__name__)

ICON = "smart_toy"

NO_RECIPE = ""
RECIPE_LABELS = {NO_RECIPE: "None", **{key: recipe.label for key, recipe in RECIPES.items()}}

INSTALL_PAGE = "install-and-sign-in"
"""The guide's page on installing a harness; a harness's own section is its label's heading id."""

NO_PRINCIPAL_HINT = "No agent principal yet: create one in Accounts (account menu), kind agent."

NOT_STATED = ""
MODEL_RUNS_LABELS = {
    NOT_STATED: "Not stated",
    LOCAL_MODEL: "This machine",
    PROVIDER_MODEL: "A provider's servers",
}

FIND_HINT = (
    "Looks for the agent harnesses on this machine, and asks each its version and sign-in with its "
    "own commands. It installs nothing and sends nothing over the network itself; a harness's own "
    "status command may."
)

RUNNING_EDGE = "box-shadow: inset 2px 0 0 var(--hw-success);"
"""A running agent's row, and its open conversation, are marked at their left edge."""

STATE_TAGS = {
    FOUND: ("found", "positive"),
    MISSING: ("not installed", "grey"),
    NOT_RUN: ("not run", "warning"),
    SLOW: ("no answer", "warning"),
    FAILED: ("check failed", "negative"),
}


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
    The header's add button adds a profile; its search button, *Find agents*, lists
    the harnesses on this machine (installed, signed in, where the model runs) and
    fills in a new profile from one. The search installs nothing: it runs each
    harness's own version and sign-in commands, with a timeout, off the UI.

    Under each agent's row, ``▸ n conversations`` unfolds its stored conversations, the
    open project's first: continue one, copy its transcript, rename or delete it. A line
    after the last agent lists the conversations whose profile is gone, for copy and delete.
    """

    def __init__(self, wrapper: EditorWrapper) -> None:
        super().__init__(wrapper)
        self._context: SessionContext | None = None
        self._dialog_host: ui.element | None = None
        self._dialog: ui.dialog | None = None
        self._statuses: dict[str, str] = {}
        self._search: asyncio.Task[object] | None = None
        self._endpoints = EndpointsSection(self)
        self._conversations = ConversationsSection(self)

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
                    endpoints = self._llm(context).endpoints()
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
                    hui.icon_action(
                        "menu_book", tooltip="The guide: setting agents up", on_click=lambda: self._guide()
                    ).mark("agent-guide")
                    hui.icon_action("travel_explore", tooltip="Find agents", on_click=self._open_find).mark(
                        "agent-find"
                    )
                    hui.icon_action(hui.icon.add, tooltip="Add an agent", on_click=self._open_add).mark(
                        "agent-add"
                    )
                principals = read_principals()
                self._statuses = {}
                self._conversations.begin()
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
                                hint=(
                                    "Start with the guide: it walks you through setting an agent up. Then "
                                    "find the agents on this machine with the search button, or add one "
                                    f"with the + button; it is stored in {state.profiles_path}."
                                ),
                            ).mark("agents-none")
                            with ui.row().classes("w-full justify-center"):
                                ui.button(
                                    "Open the guide", icon="menu_book", on_click=lambda: self._guide()
                                ).props("flat dense no-caps").mark("agents-none-guide")
                        for profile in profiles:
                            self._draw_row(state, profile, principals)
                        self._conversations.draw_leftovers(state, profiles)
                        self._endpoints.draw(endpoints)

    def _llm(self, context: SessionContext) -> LlmState:
        return context.app_data[LlmState]

    def _draw_row(self, state: ChatState, profile: AgentProfile, principals: Principals) -> None:
        """The agent's name, its tier, start or stop and its menu; then its model and its tools.

        A running agent's row is marked at its left edge, as its open conversation is.
        The rest (command, principal, where it starts) is the name's tooltip.
        """
        name = profile.name
        chat = state.chat(name)
        self._statuses[name] = _status_key(state, name)
        problem = principal_problem(profile, principals)
        tier = agent_tier(profile, principals)
        running = chat is not None and chat.alive
        row = ui.column().classes("w-full gap-0 px-2 py-1 rounded hw-list-item-hover")
        if running:
            row.style(RUNNING_EDGE)
        with row.mark(f"agent-row-{name}"):
            with ui.row().classes("w-full items-center no-wrap gap-1"):
                with (
                    hui.subject(profile.label).classes("truncate flex-1 min-w-0").mark(f"agent-name-{name}")
                ):
                    ui.tooltip(about_text(profile)).classes("whitespace-pre-line")
                if tier is not None:
                    with hui.tag(tier.value).mark(f"agent-tier-{name}"):
                        ui.tooltip(tier_text(profile, tier, principals))
                if running:
                    hui.icon_action(
                        "stop", tooltip="Stop the agent", on_click=lambda n=name: self._stop(n)
                    ).mark(f"agent-stop-{name}")
                else:
                    start = hui.icon_action(
                        "play_arrow",
                        tooltip=problem or "Start the agent and open its chat",
                        on_click=lambda n=name: self._start(n),
                    ).mark(f"agent-start-{name}")
                    if problem is not None:
                        start.disable()
                self._row_menu(profile, chat)
            hui.hint(f"model {profile.model or 'default'}").classes("truncate w-full").mark(
                f"agent-model-{name}"
            )
            with hui.hint(tools_text(profile)).classes("truncate w-full").mark(f"agent-tools-{name}"):
                ui.tooltip(own_tools_text(profile))
            if problem is not None:
                _warning(problem).mark(f"agent-problem-{profile.name}")
                self._guide_link(
                    "How to create its principal", "add-the-agent", "create-its-principal"
                ).mark(f"agent-problem-guide-{profile.name}")
            self._conversations.draw_line(state, profile)

    def _row_menu(self, profile: AgentProfile, chat: Chat | None) -> None:
        """The row's menu: its chat, edit, and a volume for its own folder."""
        name = profile.name
        with row_menu(f"agent-menu-{name}") as menu:
            if chat is not None:
                hui.menu_row("Open its chat", icon="forum", on_click=lambda n=name: self._show(n)).mark(
                    f"agent-chat-{name}"
                )
            hui.menu_row("Edit", icon=hui.icon.edit, on_click=lambda p=profile: self._open_edit(p)).mark(
                f"agent-edit-{name}"
            )
            if profile.uses_own_folder:
                # Asked each time the menu opens: the user changes volumes in the Volumes editor.
                on_open(menu, lambda p=profile: self._volume_item(p))

    def _volume_item(self, profile: AgentProfile) -> None:
        """The menu's item for the agent's own folder: make it a volume, or the volume it is."""
        name = profile.name
        volume = folder_volume(profile)
        if volume is None:
            hui.menu_row(
                "Make its folder a volume",
                icon="create_new_folder",
                tooltip=f"A volume of yours at {own_folder(name)}, to see or move in the Volumes editor",
                on_click=lambda p=profile: self._make_volume(p),
            ).mark(f"agent-make-volume-{name}")
        else:
            hui.menu_row(
                f"Its folder is the volume {volume.label}",
                icon="folder",
                enabled=False,
                tooltip=volume.key,
            ).mark(f"agent-volume-{name}")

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

    def _open_dialog(self, profile: AgentProfile | None, *, new: bool | None = None) -> None:
        """Open the profile dialog: for ``profile``, or blank; ``new`` with a profile: filled in, to add."""
        if self._context is None:
            return
        self._cancel_search()
        new = profile is None if new is None else new
        chat = self._state(self._context).chat(profile.name) if profile is not None and not new else None
        principals = read_principals()
        dialog = self._new_dialog().mark("agent-dialog")
        with dialog, hui.dialog_card("w-[520px] max-w-full"):
            hui.heading("Add an agent" if new else f"Edit {profile.label if profile else ''}")
            if new:
                name = hui.input_field(
                    label="Name (lower case, digits, - or _)", value=profile.name if profile else ""
                ).props('autocomplete="off"')
                name.mark("agent-dialog-name")
            else:
                assert profile is not None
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
            recipe_options = dict(RECIPE_LABELS)
            current_recipe = profile.recipe if profile and profile.recipe else NO_RECIPE
            if current_recipe not in recipe_options:
                recipe_options[current_recipe] = current_recipe
            recipe = hui.select_field(
                options=recipe_options, value=current_recipe, label="Haywire's recipe for this harness"
            ).classes("w-full")
            recipe.mark("agent-dialog-recipe")
            lock = ui.switch(
                "Lock its own tools (shell, files, web)",
                value=profile.own_tools != OPEN if profile else bool(current_recipe),
            ).mark("agent-dialog-lock")
            rights = hui.hint("").classes("w-full whitespace-pre-line").mark("agent-dialog-rights")

            def show_rights() -> None:
                own = (volume.value or OWN) == OWN
                lock.set_visibility(own)
                rights.set_text(
                    rights_text(str(recipe.value or NO_RECIPE), volume.value or OWN, bool(lock.value))
                )

            def pick_recipe() -> None:
                if recipe.value:
                    lock.value = True  # a recipe is there to lock; its switch change shows the rights
                show_rights()

            volume.on_value_change(lambda _e=None: show_rights())
            recipe.on_value_change(lambda _e=None: pick_recipe())
            lock.on_value_change(lambda _e=None: show_rights())
            show_rights()
            local_only = ui.switch(
                "Only for local users", value=profile.local_only if profile else True
            ).mark("agent-dialog-local-only")
            local = (
                hui.hint(local_text(bool(local_only.value)))
                .classes("w-full")
                .mark("agent-dialog-local-text")
            )
            local_only.on_value_change(lambda e: local.set_text(local_text(bool(e.value))))
            model_runs = hui.select_field(
                options=MODEL_RUNS_LABELS,
                value=(profile.model_runs if profile else None) or NOT_STATED,
                label="Where its model runs",
            ).classes("w-full")
            model_runs.mark("agent-dialog-model-runs")
            model_by = hui.input_field(
                label="Who runs the model (e.g. Ollama on localhost:11434, Anthropic)",
                value=profile.model_by if profile else "",
            ).props('autocomplete="off"')
            model_by.mark("agent-dialog-model-by")
            if chat is not None and chat.alive:
                hui.hint("The agent is running: changes take effect when it starts again.").mark(
                    "agent-dialog-running"
                )
            error = hui.error_label("").classes("whitespace-pre-line").mark("agent-dialog-error")
            error.set_visibility(False)

            def save() -> None:
                agent_name = (
                    (name.value or "").strip() if name is not None else profile.name if profile else ""
                )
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
                    own_tools=_own_tools(
                        profile, str(recipe.value or NO_RECIPE), volume.value or OWN, lock.value
                    ),
                    local_only=bool(local_only.value),
                    model_runs=model_runs.value or None,
                    model_by=(model_by.value or "").strip(),
                    recipe=str(recipe.value) or None,
                    # The model chosen in the chat stays while the harness does.
                    model=profile.model if profile is not None and parts == profile.command else None,
                )
                self._save(dialog, error, written, new=new)

            with hui.action_row().classes("mt-2"):
                if profile is not None and not new:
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
    # Find agents
    # ------------------------------------------------------------------

    def _open_find(self) -> None:
        """Open the search dialog and start the search; it runs off the UI, one row per harness."""
        if self._context is None or not self._context.can_admin():
            return
        dialog = self._new_dialog().mark("find-dialog")
        rows: dict[str, ui.element] = {}
        with dialog, hui.dialog_card("w-[640px] max-w-full"):
            hui.heading("Find agents")
            hui.hint(FIND_HINT)
            with ui.column().classes("w-full gap-1 overflow-auto").style("max-height: 60vh"):
                for harness in HARNESSES:
                    rows[harness.id] = (
                        ui.column()
                        .classes("w-full gap-0 px-2 py-1 rounded hw-list-item-hover")
                        .mark(f"find-row-{harness.id}")
                    )
            with hui.action_row().classes("mt-2"):
                ui.button("Check again", on_click=lambda: self._start_search(rows)).props("flat dense").mark(
                    "find-again"
                )
                ui.button("Close", on_click=dialog.close).props("flat dense").mark("find-close")
        dialog.on_value_change(lambda e: None if e.value else self._cancel_search())
        dialog.open()
        self._start_search(rows)

    def _start_search(self, rows: dict[str, ui.element]) -> None:
        self._cancel_search()
        for harness in HARNESSES:
            row = rows[harness.id]
            row.clear()
            with row:
                _draw_checking(harness)

        def found(finding: Finding) -> None:
            row = rows.get(finding.harness.id)
            if row is None or row.is_deleted:
                return
            row.clear()
            with row:
                self._draw_finding(finding)

        self._search = background_tasks.create(find_harnesses(found), name="haybale-agents find agents")

    def _cancel_search(self) -> None:
        """Stop a running search; its commands' process groups are killed."""
        if self._search is not None and not self._search.done():
            self._search.cancel()
        self._search = None

    def _draw_finding(self, finding: Finding) -> None:
        harness = finding.harness
        text, color = STATE_TAGS.get(finding.state, (finding.state, "grey"))
        with ui.row().classes("w-full items-center no-wrap gap-2"):
            # The name never shrinks away: hui.button is w-full by default, so Use drops it.
            hui.subject(harness.label).classes("truncate flex-1 min-w-[6rem]").mark(
                f"find-name-{harness.id}"
            )
            hui.tag(text, color=color).classes("shrink-0").mark(f"find-state-{harness.id}")
            if finding.ready:
                hui.button(
                    "Use",
                    icon="add",
                    tooltip=f"Fill in a new agent from {harness.label}",
                    on_click=lambda f=finding: self._use(f),
                ).classes(remove="w-full").classes("shrink-0 w-auto").mark(f"find-use-{harness.id}")
        if finding.state == MISSING:
            hui.hint(f"{harness.executable} is not on the studio's PATH").classes("w-full")
            self._guide_link(
                f"How to install {harness.label}", INSTALL_PAGE, heading_id(harness.label)
            ).mark(f"find-guide-{harness.id}")
            return
        details = [finding.version or harness.executable]
        if finding.state == FOUND:
            details.append(sign_in_text(finding))
        if finding.keys_set:
            details.append(f"passes {', '.join(finding.keys_set)}")
        hui.hint(" · ".join(details)).classes("w-full").mark(f"find-details-{harness.id}")
        if finding.model is not None:
            hui.hint(model_text(finding.model.runs, finding.model.by)).classes("w-full").mark(
                f"find-model-{harness.id}"
            )
        if not finding.ready and finding.why_not_ready:
            _warning(finding.why_not_ready).mark(f"find-problem-{harness.id}")
            self._guide_link(
                f"How to install {harness.label}", INSTALL_PAGE, heading_id(harness.label)
            ).mark(f"find-guide-{harness.id}")
        if harness.note:
            hui.hint(harness.note).classes("w-full").mark(f"find-note-{harness.id}")
        hui.hint(f"ran: {' · '.join(finding.ran)}" if finding.ran else "ran nothing").classes("w-full")

    def _use(self, finding: Finding) -> None:
        """Open the Add dialog filled in from ``finding``."""
        if self._context is None:
            return
        try:
            taken = {p.name for p in self._state(self._context).profiles()}
        except ProfileError:
            taken = set()
        self._open_dialog(finding.profile(taken), new=True)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _principal(self) -> str | None:
        return self._context.principal if self._context is not None else None

    def _guide(self, page: str = "", anchor: str = "") -> None:
        """Open the agents guide beside this editor, at ``page`` and heading ``anchor``."""
        if self._context is not None:
            open_guide(self._context, page, anchor)

    def _guide_link(self, text: str, page: str, anchor: str = "") -> ui.element:
        """A small link under a warning to the guide's page that fixes it."""
        return (
            ui.button(text, icon="menu_book", on_click=lambda: self._guide(page, anchor))
            .props("flat dense no-caps size=sm")
            .classes("self-start")
        )

    def _save(self, dialog: ui.dialog, error: ui.label, profile: AgentProfile, *, new: bool) -> None:
        if self._context is None or not self._context.can_admin():
            _show(error, "Changing agents needs admin access.")
            return
        try:
            self._state(self._context).save_profile(profile, new=new)
        except ProfileError as exc:
            _show(error, str(exc))
            return
        _close(dialog)  # the save's ProfilesChanged may have redrawn the editor, dialog and all
        self.wrapper.redraw()

    def _confirm_delete(self, dialog: ui.dialog, profile: AgentProfile) -> None:
        """Ask before deleting ``profile``; the edit dialog closes first.

        The confirmation is a ``Popup``, which opens beneath a dialog still on screen;
        the dialog is deleted, not just closed, so its own Delete is gone too.
        """
        client = dialog.client
        if not dialog.is_deleted:
            dialog.delete()

        def delete() -> None:
            if self._context is None or not self._context.can_admin():
                return
            try:
                self._state(self._context).delete_profile(profile.name)
            except ProfileError as exc:
                ui.notify(str(exc), type="warning")
                return
            self.wrapper.redraw()

        count = self._state(self._context).conversation_count(profile.name) if self._context else 0
        stored = (
            f" Its {count} stored conversation{'s are' if count != 1 else ' is'} deleted too, in every "
            "project: copy a transcript first from the list under its row if you want to keep it. The agent's own "
            "copy of its sessions, in the agent's data, stays."
            if count
            else ""
        )
        with client.layout:  # the handler's own slot went with the dialog
            confirm_modal(
                title=f"Delete the agent {profile.label}?",
                message=f"Its chat closes for everyone; its own folder stays, and so does a volume made "
                f"for it.{stored}",
                confirm_label=f"Delete agent and {count} conversation{'s' if count != 1 else ''}"
                if count
                else "Delete",
                danger=True,
                on_confirm=delete,
            )

    def _start(self, name: str) -> None:
        if self._context is None or not self._context.can_admin():
            return
        try:
            self._state(self._context).open(name, by=self._principal())
        except (ProfileError, ChatRefused) as exc:
            ui.notify(str(exc), type="warning")
            self.wrapper.redraw()
            return
        self._show(name)
        self.wrapper.redraw()

    def _stop(self, name: str) -> None:
        if self._context is not None and self._context.can_admin():
            self._state(self._context).stop(name)

    def _make_volume(self, profile: AgentProfile) -> None:
        """Make the agent's own folder a user volume; it is the user's from then on."""
        if self._context is None or not self._context.can_admin():
            return
        try:
            key = make_folder_volume(profile)
        except (ValueError, OSError) as exc:
            ui.notify(str(exc), type="warning")
            return
        ui.notify(
            f"Its folder is now the volume {key}. A Volumes editor open already shows it after a reload.",
            type="positive",
        )
        self.wrapper.redraw()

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
        """Redraw when an agent started or stopped, or opened another conversation; streamed text does not."""
        if self._statuses.get(signal.chat_id, "") != _status_key(self._state(context), signal.chat_id):
            self.wrapper.redraw()

    @react_on(ConversationsChanged)
    def _on_conversations_changed(self, context: SessionContext, signal: ConversationsChanged) -> None:
        """Redraw when an agent's stored conversations came, went or were renamed, where it shows."""
        if self._conversations.changed(self._state(context), signal.agent):
            self.wrapper.redraw()

    @react_on(ProfilesChanged)
    def _on_profiles_changed(self, context: SessionContext, signal: ProfilesChanged) -> None:
        self.wrapper.redraw()

    def cleanup(self) -> None:
        self._cancel_search()
        self._context = None
        self._dialog = None
        self._dialog_host = None


def _status_key(state: ChatState, name: str) -> str:
    """Return what a row shows of agent ``name``'s chat: its status and its open conversation."""
    chat = state.chat(name)
    if chat is None:
        return ""
    return f"{chat.status}:{chat.conversation.id if chat.conversation is not None else ''}"


def about_text(profile: AgentProfile) -> str:
    """Return the row's tooltip on the agent's name: what it runs, as whom, and where."""
    where = (
        f"its own folder, {own_folder(profile.name)}"
        if profile.uses_own_folder
        else f"the volume {profile.volume_key}"
    )
    lines = [
        f"runs {' '.join(profile.command)}",
        f"as the principal {profile.principal}",
        f"starts in {where}",
        model_text(profile.model_runs, profile.model_by),
    ]
    if profile.local_only:
        lines.append("only for local users: prompts from this machine only")
    return "\n".join(lines)


def local_text(local_only: bool) -> str:
    """Return who may write to the agent, for the dialog's *Only for local users*."""
    if local_only:
        return (
            "Only a browser on the studio's machine may send prompts, answer permission cards or "
            "cancel. Users on other machines who see the agent read along."
        )
    return (
        "Everyone who sees the agent may send prompts, answer permission cards or cancel, from any machine."
    )


def rights_text(recipe_id: str, volume: str, locked: bool) -> str:
    """Return what the dialog's choices give the harness's own tools, in words."""
    recipe = RECIPES.get(recipe_id)
    if volume != OWN:
        harness = recipe.label if recipe is not None else "the harness"
        try:
            location = volume_location(volume)
        except (VolumeError, ValueError):
            location = None
        found = folder_settings_in(recipe_id, location) if location is not None else []
        if recipe is None:
            where = "That folder decides what the harness may do there, merged with your global settings."
        elif found:
            where = f"That folder has settings for {harness}: {', '.join(found)}. They decide what it may do there."
        else:
            where = f"That folder has no settings for {harness}: it runs with your global settings."
        return f"{where}\nHaywire adds no lock there; the agent counts as at least edit."
    if not locked:
        return "Its shell, file and web tools stay on; the agent counts as at least edit."
    if recipe is None:
        return (
            "Haywire has no recipe for this harness: locked is your declaration, and nothing enforces it. "
            "Lock it in the harness's own settings first."
        )
    passes = f"sets {', '.join(recipe.env_names)}" if recipe.env_names else "adds options to its session"
    return f"Haywire's recipe turns off {recipe.turns_off}. It {passes}; {recipe.checked_text}."


def heading_id(text: str) -> str:
    """Return the id the guide's Markdown gives a heading (markdown2's ``header-ids``)."""
    return re.sub(r"[-\s]+", "-", re.sub(r"[^\w\s-]", "", text).strip().lower())


def _own_tools(profile: AgentProfile | None, recipe_id: str, volume: str, locked: object) -> str:
    """Return the ``own_tools`` the dialog's choices store.

    Outside its own folder the folder decides, stored as ``open``. Locked with a recipe
    stores the recipe's level; without one, a declaration already in the file is kept.
    """
    if volume != OWN or not locked:
        return OPEN
    recipe = RECIPES.get(recipe_id)
    if recipe is not None:
        return recipe.level
    if profile is not None and profile.own_tools != OPEN:
        return profile.own_tools
    return LOCKED


def _show(error: ui.label, message: str) -> None:
    error.set_text(message)
    error.set_visibility(True)


def _close(dialog: ui.dialog) -> None:
    if not dialog.is_deleted:
        dialog.close()


def _warning(text: str) -> ui.label:
    """A warning line in a row: hint-sized and wrapping (``hui.warning_label`` is padded and truncates)."""
    return hui.hint(text).classes("w-full").style("color: var(--hw-warning) !important;")


def _draw_checking(harness: Harness) -> None:
    with ui.row().classes("w-full items-center no-wrap gap-1"):
        hui.subject(harness.label).classes("truncate flex-1 min-w-0")
        ui.spinner(size="xs").mark(f"find-checking-{harness.id}")
    commands = harness.commands()
    may_run = f" · may run: {' · '.join(commands)}" if commands else " · runs nothing"
    hui.hint(f"looking for {harness.executable}{may_run}").classes("w-full")


def sign_in_text(finding: Finding) -> str:
    """Return the finding's sign-in in words."""
    if finding.harness.status is None:
        return "sign-in not checked (it has no status command)"
    sign_in = finding.sign_in
    if sign_in is None:
        return "sign-in not checked"
    if sign_in.signed_in is True:
        return f"signed in ({sign_in.how})" if sign_in.how else "signed in"
    if sign_in.signed_in is False:
        return f"not signed in ({sign_in.how})" if sign_in.how else "not signed in"
    return f"sign-in unknown: {sign_in.how}" if sign_in.how else "sign-in unknown"


def model_text(runs: str | None, by: str) -> str:
    """Return where a model runs, in words."""
    if runs == LOCAL_MODEL:
        return f"model on this machine: {by}" if by else "model on this machine"
    if runs == PROVIDER_MODEL:
        return f"model on a provider's servers: {by}" if by else "model on a provider's servers"
    return f"model: not determined ({by})" if by else "model: not stated"
