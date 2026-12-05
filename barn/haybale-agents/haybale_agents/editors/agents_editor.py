"""AgentsEditor — the agent profiles: made, edited, started and stopped by an admin.

Admin-only, beside the Volumes editor. It writes the per-user profiles file
(``chat.profiles``), never a setting a workspace can override. Starting an agent
opens its chat in the Chat editor, as a sub-tab every session that may see the
agent gets too. *Add an agent* opens on the programs Haywire has a recipe for, found
on this machine as the dialog opens (``chat.harnesses``; it installs nothing), and
*Other program…*; picking one opens its settings.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shlex
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from nicegui import background_tasks, ui

from haybale_agents.chat.access import (
    OPEN_TIER,
    Principals,
    agent_tier,
    principal_problem,
    principal_tier,
    read_principals,
    tier_text,
)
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
from haybale_agents.chat.profiles import OPEN, SANDBOXED, AgentProfile, ProfileError, own_folder
from haybale_agents.chat.recipes import RECIPES, mode_text, mode_words
from haybale_agents.chat.signals import ChatChanged, ConversationsChanged, ProfilesChanged, ShowChat
from haybale_agents.chat.volumes import OWN, folder_volume, folder_volume_request, volume_choices
from haybale_agents.editors.chat_editor import ChatEditor
from haybale_agents.editors.conversation_list import ConversationsSection
from haybale_agents.editors.endpoints_section import EndpointsSection
from haybale_agents.editors.guide_editor import guide_pages, open_guide
from haybale_agents.editors.row_menu import row_menu
from haybale_agents.editors.scroll import filling_scroll_area
from haybale_agents.states.chat_state import ChatRefused, ChatState
from haybale_agents.states.chat_view import ChatView
from haybale_agents.states.llm_state import LlmState
from haywire.api.workbench import (
    AccessTier,
    BaseEditor,
    Reveal,
    SlotName,
    VolumesChanged,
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

INSTALL_PAGE = "install-and-sign-in"
"""The guide's page on installing a harness; a harness's own section is its label's heading id."""

NO_PRINCIPAL_HINT = "No agent principal yet: create one in Accounts (account menu), kind agent."

PRINCIPAL_LABEL = "Studio tools access level (principal)"

SANDBOXED_TEXT = "Agent can only use the studio tools with the access level of the set principal"
OPEN_TEXT = (
    "Agent can use the studio tools with the access level of the set principal, combined with its own "
    "tools (like shell, files, web), and the ones found in the specified folder"
)

OPEN_NEEDS = f"An open agent needs a principal with {OPEN_TIER.value} access."

OTHER_PAGE = "other-programs"
"""The guide's page on programs Haywire has no recipe for."""

SEARCH_HINT = (
    "Haywire looks for these programs on this machine and asks each its version and sign-in with its "
    "own commands. It installs nothing and sends nothing over the network itself; a program's own "
    "status command may."
)

OTHER_WARNING = (
    "Open only: Haywire does not restrict another program. What it may do on this machine is your "
    "responsibility, set in its own settings."
)

LOCAL = "local"
ANYONE = "anyone"
CHAT_CHOICES = {LOCAL: "Users on the studio's machine", ANYONE: "Everyone who sees it"}
"""*Who may chat with it*: the profile's ``local_only``."""

RUNNING_EDGE = "box-shadow: inset 2px 0 0 var(--hw-success);"
"""A running agent's row, and its open conversation, are marked at their left edge."""

NOT_READY_TAG = ("not ready", "warning")
"""The tag of a program that is installed but cannot start yet (its ACP adapter is missing)."""

STATE_TAGS = {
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
    reaches the agent's see it there too. An agent counts as its principal's tier. A
    profile whose principal is not in the roster does not start: create the principal in
    Accounts first. An open agent needs a principal with `admin`; with less it does not
    start either. An edit of a running agent's profile takes effect when it starts again.

    The header's add button opens *Add an agent* on the programs Haywire has a recipe for,
    each found as the dialog opens (installed, version, signed in, whether its recipe was
    checked with that version), and *Other program…*. The search installs nothing: it runs
    each program's own version and sign-in commands, with a timeout, off the UI. Picking a
    program opens its settings: *Sandboxed* or *Open*, *Starts in* (Open only), the
    principal (*Studio tools access level*) and *Who may chat with it*. An Open agent is
    added or saved only with an `admin` principal. *Edit* in a row's ⋮ menu opens straight
    on the settings; *Delete* there asks first. For an agent that starts in its own folder,
    *Make its folder a volume* there opens the Volumes editor's *Add a volume* dialog filled
    in (``RevealAddVolume``); the user adds the volume or cancels. Once a volume points at
    the folder the menu names it instead, and redraws on ``VolumesChanged``.

    The LLM endpoints sit below the agents, under a header bar of their own; the line
    between them can be dragged. Their *Add* is a wizard: a server (an OpenAI-compatible
    API), or an agent program, so a Claude Code or Codex subscription answers the Ask LLM
    and Stream LLM nodes. An agent program's form starts the program once, with no prompt,
    to offer its models as a menu. A chat agent never answers a node.

    Under each agent's row, `▸ n conversations` unfolds its stored conversations, the
    open project's first: continue one, copy its transcript, rename or delete it. A line
    after the last agent lists the conversations whose profile is gone, for copy and delete.
    """

    def __init__(self, wrapper: EditorWrapper) -> None:
        super().__init__(wrapper)
        self._context: SessionContext | None = None
        self._dialog_host: ui.element | None = None
        self._dialog: ui.dialog | None = None
        self._statuses: dict[str, str] = {}
        self._folder_volumes: dict[str, str | None] = {}
        """The volume key each own-folder agent's menu shows for its folder, or ``None``."""
        self._search: asyncio.Task[object] | None = None
        self._split: float | None = None
        """Where the user dragged the line between the agents and the endpoints, in percent."""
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
                        hui.button(
                            "Read the file again", icon=hui.icon.refresh, on_click=self.wrapper.redraw
                        ).mark("agents-reread")
                    return
                principals = read_principals()
                self._statuses = {}
                self._folder_volumes = {}
                self._conversations.begin()
                split = self._split if self._split is not None else (60 if profiles else 25)
                splitter = (
                    ui.splitter(horizontal=True, value=split, limits=(10, 90))
                    .classes("w-full")
                    .style("flex: 1 1 0; min-height: 0;")
                    .mark("agents-split")
                )
                splitter.on_value_change(lambda e: setattr(self, "_split", e.value))
                with splitter.before, ui.column().classes("w-full h-full gap-0 no-wrap"):
                    with hui.slot_header("Agents", icon=ICON):
                        hui.icon_action(
                            "menu_book",
                            tooltip="The guide: setting agents up",
                            on_click=lambda: self._guide(),
                        ).mark("agent-guide")
                        hui.icon_action(hui.icon.add, tooltip="Add an agent", on_click=self._open_add).mark(
                            "agent-add"
                        )
                    with filling_scroll_area(), ui.column().classes("w-full gap-0 p-1"):
                        if not profiles:
                            with ui.column().classes("w-full items-center py-4").mark("agents-none"):
                                ui.button(
                                    "Open the guide", icon="menu_book", on_click=lambda: self._guide()
                                ).props("outline no-caps").mark("agents-none-guide")
                        for profile in profiles:
                            self._draw_row(state, profile, principals)
                        self._conversations.draw_leftovers(state, profiles)
                with splitter.after, ui.column().classes("w-full h-full gap-0 no-wrap"):
                    self._endpoints.draw(endpoints)

    def _llm(self, context: SessionContext) -> LlmState:
        return context.app_data[LlmState]

    def _draw_row(self, state: ChatState, profile: AgentProfile, principals: Principals) -> None:
        """The agent's name, its tier, start or stop and its menu; then its model, and sandboxed or open.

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
            with hui.hint(mode_words(profile)).classes("truncate w-full").mark(f"agent-mode-{name}"):
                ui.tooltip(mode_text(profile))
            if problem is not None:
                _warning(problem).mark(f"agent-problem-{profile.name}")
                if principal_tier(profile.principal, principals) is None:
                    self._guide_link(
                        "How to create its principal", "add-the-agent", "create-its-principal"
                    ).mark(f"agent-problem-guide-{profile.name}")
                else:  # its principal's tier is too low for an open agent
                    _small_link(
                        "Change it in Edit", hui.icon.edit, lambda p=profile: self._open_edit(p)
                    ).mark(f"agent-problem-edit-{profile.name}")
            self._conversations.draw_line(state, profile)

    def _row_menu(self, profile: AgentProfile, chat: Chat | None) -> None:
        """The row's menu: its chat, edit, a volume for its own folder, and delete."""
        name = profile.name
        with row_menu(f"agent-menu-{name}"):
            if chat is not None:
                hui.menu_row("Open its chat", icon="forum", on_click=lambda n=name: self._show(n)).mark(
                    f"agent-chat-{name}"
                )
            hui.menu_row("Edit", icon=hui.icon.edit, on_click=lambda p=profile: self._open_edit(p)).mark(
                f"agent-edit-{name}"
            )
            if profile.uses_own_folder:
                self._volume_item(profile)
            hui.menu_row(
                "Delete",
                icon=hui.icon.delete,
                tooltip="Delete this agent, for everyone",
                on_click=lambda p=profile: self._confirm_delete(p),
            ).mark(f"agent-delete-{name}")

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
        """Open *Add an agent* on its program list, and start the search."""
        if self._context is None or not self._context.can_admin():
            return
        self._cancel_search()
        dialog = self._new_dialog().mark("agent-dialog")
        with dialog, hui.dialog_card("w-[600px] max-w-full"):
            body = ui.column().classes("w-full gap-2")
        dialog.on_value_change(lambda e: None if e.value else self._cancel_search())
        self._draw_programs(dialog, body)
        dialog.open()

    def _open_edit(self, profile: AgentProfile) -> None:
        """Open the dialog straight on ``profile``'s settings."""
        if self._context is None:
            return
        self._cancel_search()
        dialog = self._new_dialog().mark("agent-dialog")
        with dialog, hui.dialog_card("w-[560px] max-w-full"):
            body = ui.column().classes("w-full gap-2")
        self._draw_settings(dialog, body, profile, new=False)
        dialog.open()

    # ------------------------------------------------------------------
    # The program list
    # ------------------------------------------------------------------

    def _draw_programs(self, dialog: ui.dialog, body: ui.element) -> None:
        """The programs Haywire has a recipe for, searched for now, and *Other program…*."""
        body.clear()
        rows: dict[str, ui.element] = {}
        with body:
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                hui.heading("Add an agent").classes("flex-1")
                ui.button(
                    "Check again",
                    icon=hui.icon.refresh,
                    on_click=lambda: self._start_search(dialog, body, rows),
                ).props("flat dense no-caps").mark("programs-again")
            with ui.column().classes("w-full gap-2 overflow-auto").style("max-height: 60vh"):
                for harness in HARNESSES:
                    rows[harness.id] = ui.column().classes("w-full gap-0").mark(f"program-{harness.id}")
                self._draw_other(dialog, body)
            commands = [command for harness in HARNESSES for command in harness.commands()]
            hui.hint(f"Checks with: {' · '.join(commands)}").classes("w-full").mark("programs-commands")
            hui.hint(SEARCH_HINT).classes("w-full")
            with hui.action_row().classes("mt-2"):
                ui.button("Cancel", on_click=dialog.close).props("flat dense").mark("agent-dialog-cancel")
        self._start_search(dialog, body, rows)

    def _start_search(self, dialog: ui.dialog, body: ui.element, rows: dict[str, ui.element]) -> None:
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
                self._draw_finding(dialog, body, finding)

        self._search = background_tasks.create(find_harnesses(found), name="haybale-agents find programs")

    def _cancel_search(self) -> None:
        """Stop a running search; its commands' process groups are killed."""
        if self._search is not None and not self._search.done():
            self._search.cancel()
        self._search = None

    def _draw_finding(self, dialog: ui.dialog, body: ui.element, finding: Finding) -> None:
        """A program's block: installed, version, signed in, checked; picking it opens its settings.

        Every line of a program sits in its block, aligned under its name; only a block
        that can be picked is clickable, and it says so on its right.
        """
        harness = finding.harness
        pid = harness.id
        block = _program_block(clickable=finding.ready)
        if finding.ready:
            block.on("click", lambda _e=None: self._pick(dialog, body, finding))
        with block.mark(f"program-pick-{pid}" if finding.ready else f"program-line-{pid}"):
            with _program_head(harness.label, summary_text(finding), mark=pid):
                if finding.ready:
                    _pick_affordance("Sandboxed or Open")
                else:
                    text, color = (
                        NOT_READY_TAG
                        if finding.state == FOUND
                        else STATE_TAGS.get(finding.state, (finding.state, "grey"))
                    )
                    hui.tag(text, color=color).classes("shrink-0").mark(f"program-state-{pid}")
            if finding.state == MISSING:
                hui.hint(f"{harness.executable} is not on the studio's PATH").classes("w-full")
                self._install_link(harness)
                return
            # Without the version the check is about (an adapter not found), nothing is said.
            if finding.state == FOUND and finding.checked_version and not finding.checked:
                _warning(
                    f"Haywire checked its recipe with {', '.join(harness.recipe.checked)}, not with this version"
                ).mark(f"program-unchecked-{pid}")
            if not finding.ready and finding.why_not_ready:
                _warning(finding.why_not_ready).mark(f"program-problem-{pid}")
                self._install_link(harness)
            if finding.ready and harness.note:
                hui.hint(harness.note).classes("w-full").mark(f"program-note-{pid}")

    def _draw_other(self, dialog: ui.dialog, body: ui.element) -> None:
        """*Other program…*: a command of the user's own, always Open."""
        block = _program_block(clickable=True)
        block.on("click", lambda _e=None: self._pick(dialog, body, None))
        with block.mark("program-pick-other"), _program_head("Other program…", "any ACP command"):
            _pick_affordance("Open only")

    def _pick(self, dialog: ui.dialog, body: ui.element, finding: Finding | None) -> None:
        """Open the settings of a new agent for ``finding``'s program, or for another program."""
        if self._context is None:
            return
        try:
            taken = {p.name for p in self._state(self._context).profiles()}
        except ProfileError:
            taken = set()
        profile = (
            finding.profile(taken) if finding is not None else AgentProfile(name="", label="", principal="")
        )
        self._draw_settings(dialog, body, profile, new=True)

    # ------------------------------------------------------------------
    # The settings
    # ------------------------------------------------------------------

    def _draw_settings(
        self, dialog: ui.dialog, body: ui.element, profile: AgentProfile, *, new: bool
    ) -> None:
        """Sandboxed or Open, *Starts in* (Open only), the principal, *Who may chat with it*; then the rest.

        ``new``: ``profile`` is the one the pick proposes, to add; the dialog goes back to
        the program list. Otherwise it edits ``profile``.
        """
        if self._context is None:
            return
        self._cancel_search()
        body.clear()
        recipe = RECIPES.get(profile.program) if profile.program is not None else None
        chat = None if new else self._state(self._context).chat(profile.name)
        principals = read_principals()
        title = profile.label if recipe is not None or not new else "another program"
        with body:
            with ui.row().classes("w-full items-center no-wrap gap-1"):
                if new:
                    hui.icon_action(
                        "arrow_back",
                        tooltip="Back to the programs",
                        on_click=lambda: self._draw_programs(dialog, body),
                    ).mark("agent-dialog-back")
                hui.heading(f"Add {title}" if new else f"Edit {profile.label}")
            if new:
                name = hui.input_field(label="Name (lower case, digits, - or _)", value=profile.name).props(
                    'autocomplete="off"'
                )
                name.mark("agent-dialog-name")
            else:
                hui.info_row("Name", profile.name, label_width="w-28")
                name = None
            command: ui.input | None = None
            mode: ui.toggle | None = None
            if recipe is not None:
                hui.info_row(
                    "Program", f"{recipe.label}: {' '.join(profile.argv)}", label_width="w-28"
                ).mark("agent-dialog-program")
                mode = (
                    ui.toggle({SANDBOXED: "Sandboxed", OPEN: "Open"}, value=profile.mode)
                    .props("no-caps dense")
                    .mark("agent-dialog-mode")
                )
            else:
                command = hui.input_field(
                    label="Command, as in a shell (e.g. gemini --acp)", value=shlex.join(profile.command)
                ).props('autocomplete="off"')
                command.mark("agent-dialog-command")
                _warning(OTHER_WARNING).mark("agent-dialog-other")
                self._guide_link("Commands for other programs", OTHER_PAGE).mark("agent-dialog-other-guide")
            rights = hui.hint("").classes("w-full").mark("agent-dialog-rights")
            current_volume = profile.volume_key
            volume = hui.select_field(
                options=volume_choices(current_volume), value=current_volume or OWN, label="Starts in"
            ).classes("w-full")
            volume.mark("agent-dialog-volume")

            principal = self._principal_field(profile, principals)
            needs = _warning("").mark("agent-dialog-needs-admin")
            local_only = hui.select_field(
                options=CHAT_CHOICES,
                value=LOCAL if profile.local_only else ANYONE,
                label="Who may chat with it",
            ).classes("w-full")
            local_only.mark("agent-dialog-local-only")
            local = (
                hui.hint(local_text(profile.local_only)).classes("w-full").mark("agent-dialog-local-text")
            )
            local_only.on_value_change(lambda e: local.set_text(local_text(e.value != ANYONE)))
            with hui.expansion_section("Label and environment", default_open=False):
                label = hui.input_field(label="Label", value=profile.label).mark("agent-dialog-label")
                env = hui.input_field(
                    label="Environment variables passed through (names, comma separated)",
                    value=", ".join(profile.env),
                ).props('autocomplete="off"')
                env.mark("agent-dialog-env")
            if chat is not None and chat.alive:
                hui.hint("The agent is running: changes take effect when it starts again.").mark(
                    "agent-dialog-running"
                )
            error = hui.error_label("").classes("whitespace-pre-line").mark("agent-dialog-error")
            error.set_visibility(False)

            def is_sandboxed() -> bool:
                return mode is not None and mode.value == SANDBOXED

            def allowed() -> bool:
                """Open needs a principal with ``OPEN_TIER``; Add and Save wait for one."""
                if is_sandboxed():
                    return True
                tier = principal_tier(str(principal.value or ""), principals)
                return tier is not None and tier.satisfies(OPEN_TIER)

            def show() -> None:
                sandboxed = is_sandboxed()
                volume.set_visibility(not sandboxed)
                rights.set_text(rights_text(sandboxed))
                ok = allowed()
                needs.set_text(open_needs_text(principal.value, principals, can_sandbox=mode is not None))
                needs.set_visibility(not ok)
                save_button.set_enabled(ok)

            def save() -> None:
                if not allowed():
                    return
                agent_name = (name.value or "").strip() if name is not None else profile.name
                parts: tuple[str, ...] = ()
                if command is not None:
                    try:
                        parts = tuple(shlex.split(command.value or ""))
                    except ValueError as exc:
                        _show(error, f"The command cannot be read: {exc}")
                        return
                    if not parts:
                        _show(error, "Give the command that starts the program in ACP mode.")
                        return
                sandboxed = is_sandboxed()
                same_program = not new and (command is None or parts == profile.command)
                written = AgentProfile(
                    name=agent_name,
                    label=(label.value or "").strip() or (recipe.label if recipe else agent_name),
                    principal=str(principal.value or "").strip(),
                    program=profile.program,
                    sandboxed=sandboxed,
                    path=profile.path,
                    command=parts,
                    env=tuple(
                        v for v in (s.strip() for s in (env.value or "").replace(" ", ",").split(",")) if v
                    ),
                    volume_key=None if sandboxed else volume.value or None,
                    local_only=local_only.value != ANYONE,
                    # The model chosen in the chat stays while the program does.
                    model=profile.model if same_program else None,
                )
                self._save(dialog, error, written, new=new)

            with hui.action_row().classes("mt-2"):
                ui.button("Cancel", on_click=dialog.close).props("flat dense").mark("agent-dialog-cancel")
                save_button = hui.confirm_button("Add" if new else "Save", on_click=save).mark(
                    "agent-dialog-save"
                )
            if mode is not None:
                mode.on_value_change(lambda _e=None: show())
            principal.on_value_change(lambda _e=None: show())
            show()

    def _principal_field(self, profile: AgentProfile | None, principals: Principals) -> ui.element:
        """The principal: the roster's agent principals, or a name while authentication is off."""
        current = profile.principal if profile else ""
        if principals is None:
            field = hui.input_field(label=PRINCIPAL_LABEL, value=current).props('autocomplete="off"')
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
            hui.select_field(options=options, value=current or None, label=PRINCIPAL_LABEL)
            .classes("w-full")
            .mark("agent-dialog-principal")
        )

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _principal(self) -> str | None:
        return self._context.principal if self._context is not None else None

    def _guide(self, page: str = "", anchor: str = "") -> None:
        """Open the agents guide beside this editor, at ``page`` and heading ``anchor``."""
        if self._context is not None:
            open_guide(self._context, page, anchor)

    def _install_link(self, harness: Harness) -> None:
        """The guide's install section for ``harness``'s program, when the guide has one."""
        anchor = heading_id(harness.label)
        if anchor in guide_headings(INSTALL_PAGE):
            self._guide_link(f"How to install {harness.label}", INSTALL_PAGE, anchor).mark(
                f"program-guide-{harness.id}"
            )

    def _guide_link(self, text: str, page: str, anchor: str = "") -> ui.element:
        """A small link under a warning to the guide's page that fixes it."""
        return _small_link(text, "menu_book", lambda: self._guide(page, anchor))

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

    def _confirm_delete(self, profile: AgentProfile) -> None:
        """Ask before deleting ``profile``: *Delete* in its row's menu."""
        if self._context is None or not self._context.can_admin():
            return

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
        confirm_modal(
            title=f"Delete the agent {profile.label}?",
            message=f"Its chat closes for everyone; its own folder stays, and so does any volume that "
            f"points at it.{stored}",
            confirm_label=f"Delete agent and {count} conversation{'s' if count != 1 else ''}"
            if count
            else "Delete",
            danger=True,
            on_confirm=delete,
        )

    def _volume_item(self, profile: AgentProfile) -> None:
        """The menu's item for the agent's own folder: ask for a volume, or name the volume it is."""
        name = profile.name
        volume = folder_volume(profile)
        self._folder_volumes[name] = volume.key if volume is not None else None
        if volume is None:
            hui.menu_row(
                "Make its folder a volume",
                icon="create_new_folder",
                tooltip=f"Opens the Volumes editor's Add dialog for {own_folder(name)}",
                on_click=lambda p=profile: self._ask_for_volume(p),
            ).mark(f"agent-make-volume-{name}")
        else:
            hui.menu_row(
                f"Its folder is the volume {volume.label}",
                icon="folder",
                enabled=False,
                tooltip=volume.key,
            ).mark(f"agent-volume-{name}")

    def _ask_for_volume(self, profile: AgentProfile) -> None:
        """Make the agent's own folder if it is missing, and ask the Volumes editor to add it as a volume.

        The user adds the volume or cancels in the Volumes editor; nothing here writes the volumes file.
        """
        context = self._context
        if context is None or not context.can_admin():
            return
        try:
            own_folder(profile.name).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            ui.notify(f"Its folder could not be made: {exc}", type="warning")
            return
        context.session.publish(folder_volume_request(profile))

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

    @react_on(VolumesChanged)
    def _on_volumes_changed(self, context: SessionContext, signal: VolumesChanged) -> None:
        """Redraw when a volume came to, or left, an agent's own folder: its menu names it."""
        try:
            profiles = self._state(context).profiles()
        except ProfileError:
            return
        now: dict[str, str | None] = {}
        for profile in profiles:
            if profile.uses_own_folder:
                volume = folder_volume(profile)
                now[profile.name] = volume.key if volume is not None else None
        if now != self._folder_volumes:
            self.wrapper.redraw()

    def cleanup(self) -> None:
        self._cancel_search()
        self._endpoints.cancel_tasks()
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
        f"runs {' '.join(profile.argv)}",
        f"as the principal {profile.principal}",
        f"starts in {where}",
    ]
    if profile.local_only:
        lines.append("only for local users: prompts from this machine only")
    return "\n".join(lines)


def local_text(local_only: bool) -> str:
    """Return who may write to the agent, for the dialog's *Who may chat with it*."""
    if local_only:
        return (
            "Only a browser on the studio's machine may send prompts, answer permission cards or "
            "cancel. Users on other machines who see the agent read along."
        )
    return (
        "Everyone who sees the agent may send prompts, answer permission cards or cancel, from any machine."
    )


def rights_text(sandboxed: bool) -> str:
    """Return what the agent may do, Sandboxed or Open, in one sentence."""
    return SANDBOXED_TEXT if sandboxed else OPEN_TEXT


def open_needs_text(principal: object, principals: Principals, *, can_sandbox: bool) -> str:
    """Return why an open agent cannot be added with ``principal``, and what to do.

    Args:
        principal: the principal field's value: a name, or ``None`` while none is chosen.
        principals: the roster, as :func:`read_principals` answered it.
        can_sandbox: whether the program has a recipe, so *Sandboxed* is a way out too.
    """
    tier = principal_tier(str(principal or ""), principals)
    has = f" {principal} has {tier.value}." if principal and tier is not None else ""
    fix = (
        " Choose a principal with it, or make the agent Sandboxed."
        if can_sandbox
        else " Choose a principal with it."
    )
    return f"{OPEN_NEEDS}{has}{fix}"


def guide_headings(slug: str) -> set[str]:
    """Return the ids of the headings on the guide's page ``slug``; empty without that page."""
    page = next((p for p in guide_pages() if p.slug == slug), None)
    if page is None:
        return set()
    text = page.path.read_text(encoding="utf-8")
    return {heading_id(found.group(1)) for found in re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$", text)}


def heading_id(text: str) -> str:
    """Return the id the guide's Markdown gives a heading (markdown2's ``header-ids``)."""
    return re.sub(r"[-\s]+", "-", re.sub(r"[^\w\s-]", "", text).strip().lower())


def _show(error: ui.label, message: str) -> None:
    error.set_text(message)
    error.set_visibility(True)


def _close(dialog: ui.dialog) -> None:
    if not dialog.is_deleted:
        dialog.close()


def _warning(text: str) -> ui.label:
    """A warning line in a row: hint-sized and wrapping (``hui.warning_label`` is padded and truncates)."""
    return hui.hint(text).classes("w-full").style("color: var(--hw-warning) !important;")


def _small_link(text: str, icon: str, on_click: Callable[[], None]) -> ui.button:
    """A small link under a warning, to what fixes it; a click does not reach the row beneath."""
    return (
        ui.button(text, icon=icon, on_click=on_click)
        .props('flat dense no-caps size=sm padding="0"')
        .classes("self-start")
        .style("color: var(--hw-accent);")
        .on("click.stop", lambda _e: None)
    )


def _program_block(*, clickable: bool) -> ui.column:
    """A program's block in the list: its head, then its details, all at one indent."""
    block = (
        ui.column().classes("w-full gap-1 px-3 py-2 rounded").style("border: 1px solid var(--hw-border);")
    )
    if clickable:
        block.classes("cursor-pointer hw-list-item-hover")
    return block


@contextmanager
def _program_head(label: str, summary: str, *, mark: str | None = None) -> Iterator[None]:
    """A block's first line: the program's name and its summary; the caller adds the right end."""
    with ui.row().classes("w-full items-center no-wrap gap-2"):
        name = hui.subject(label).classes("shrink-0")
        line = hui.hint(summary).classes("truncate flex-1 min-w-0")
        if mark is not None:
            name.mark(f"program-name-{mark}")
            line.mark(f"program-summary-{mark}")
        yield


def _pick_affordance(text: str) -> None:
    """The right end of a block that can be picked: what picking it chooses, and a chevron."""
    hui.hint(text).classes("shrink-0")
    ui.icon("chevron_right").classes("shrink-0 hw-text-dim")


def _draw_checking(harness: Harness) -> None:
    with _program_block(clickable=False), _program_head(harness.label, f"looking for {harness.executable}…"):
        ui.spinner(size="xs").mark(f"program-checking-{harness.id}")


def summary_text(finding: Finding) -> str:
    """Return a found program's version and sign-in, in short (``2.4.3 · signed in``)."""
    if finding.state == MISSING:
        return ""
    if finding.state != FOUND:
        return finding.reason
    parts = [finding.checked_version or finding.version or "version unknown"]
    if finding.harness.status is not None:
        parts.append(sign_in_text(finding))
    if finding.keys_set:
        parts.append(f"passes {', '.join(finding.keys_set)}")
    return " · ".join(parts)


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
