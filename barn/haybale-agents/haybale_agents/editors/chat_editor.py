"""ChatEditor — the chats with agents, in the ASIDE slot, one sub-tab per chat.

An admin starts an agent in the Agents editor; its chat opens here, and every
session whose tier reaches the agent's gets its sub-tab (``chat.access``), compared
against the roster at every redraw. A chat shows the agent's answer as it streams,
its tool calls with their status, and its permission requests as cards with the
agent's own options, which wait for a person. Changes reach every session in place;
a chat started or closed redraws the tab. The tab's badge counts the permission
requests waiting in the chats this session sees.

A chat shows one of its agent's stored conversations (``chat.history``). An admin
picks it in the picker: a new one, or one to continue, the open project's first.
The picker is this session's: the conversation goes on for everyone else until the
admin picks another.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nicegui import ui

from haybale_agents.chat.access import Principals, agent_tier, may_see, may_write, read_principals, tier_text
from haybale_agents.chat.history import TITLE_MAX, Conversation, HistoryError
from haybale_agents.chat.profiles import ProfileError
from haybale_agents.chat.session import (
    FAILED,
    READY,
    RUNNING,
    STARTING,
    STOPPED,
    Chat,
    ChatBusy,
    preview,
)
from haybale_agents.chat.signals import ChatChanged, ConversationsChanged, ShowChat
from haybale_agents.chat.transcript import (
    AGENT,
    ANSWERED,
    CANCELLED,
    THOUGHT,
    USER,
    WITHDRAWN,
    Entry,
    NoticeEntry,
    PermissionEntry,
    TextEntry,
    ToolEntry,
)
from haybale_agents.editors.conversation_list import (
    PICK,
    ConversationList,
    confirm_open,
    conversation_markdown,
)
from haybale_agents.editors.row_menu import row_menu
from haybale_agents.states.chat_state import ChatRefused, ChatState
from haybale_agents.states.chat_view import ChatView
from haywire.api.workbench import (
    AccessTier,
    BaseEditor,
    SlotName,
    confirm_modal,
    editor,
    hui,
    react_on,
    resolve_tier,
)

if TYPE_CHECKING:
    from nicegui.element import Element

    from haywire.api.workbench import EditorWrapper, SessionContext

ICON = "forum"

HEADER_BORDER = "border-bottom: 1px solid var(--hw-border);"

LOCAL_ONLY_TEXT = "Only for local users: your browser is on another machine, so you read along."

_STATUS_TEXT = {
    STOPPED: "Stopped",
    STARTING: "Starting…",
    READY: "",  # the usual state, so nothing to say
    RUNNING: "Working…",
    FAILED: "Failed",
}

_TOOL_ICONS = {
    "pending": "schedule",
    "in_progress": "autorenew",
    "completed": "check_circle",
    "failed": "error",
}

_NOTICE_TONES = {"info": "--hw-text-dim", "warning": "--hw-warning", "error": "--hw-danger"}


@editor(
    label="Chat",
    icon=ICON,
    default_slot=SlotName.ASIDE,
    description="Chat with the agents an admin started; they reach the studio through the Farmhand bridge.",
    requires=AccessTier.VIEW,
)
class ChatEditor(BaseEditor):
    """The agents an admin started, one sub-tab each; you see those your tier reaches.

    An agent counts as its principal's tier, and as at least ``edit`` when its
    harness keeps its own tools. *Send* asks the agent; while it works, *Cancel*
    asks it to stop. When it asks for permission, a card shows the options it
    offers; nothing is answered for you. A profile *only for local users* takes
    prompts and answers only from a browser on the studio's machine. Admins start or stop
    an agent (▶/■ in the header) or close its chat here. The header's ⋮ menu
    copies the conversation to the clipboard as Markdown. The agent's own tools
    (shell, files, web) are the harness's: the chat shows what the agent reports,
    but cannot stop what it does outside the studio.

    Conversations are stored and shared by everyone who sees the agent. Admins pick
    one with the history button (a new one, or one to continue, picked up by the
    agent where it can, else shown while the agent starts fresh), rename it from the
    header's ⋮ menu, and delete one from the picker; the Agents editor lists them under each
    agent's row too. Closing a chat keeps its conversation.
    """

    def __init__(self, wrapper: EditorWrapper) -> None:
        super().__init__(wrapper)
        self._context: SessionContext | None = None
        self._principals: Principals = None
        self._shown_ids: tuple[str, ...] = ()
        self._chat: Chat | None = None
        self._can_write = False
        self._tab_row: ui.element | None = None
        self._tabs_shown: tuple[tuple[str, int, bool, str], ...] | None = None
        self._list: ui.column | None = None
        self._scroll: ui.scroll_area | None = None
        self._footer: ui.element | None = None
        self._status: ui.label | None = None
        self._controls: ui.row | None = None
        self._controls_shown: bool | None = None
        self._where: ui.label | None = None
        self._prompt: ui.textarea | None = None
        self._views: dict[str, tuple[int, ui.element, ui.markdown | None]] = {}
        self._footer_shown: tuple[object, ...] | None = None
        self._notes_dismissed: dict[str, int] = {}
        """Per chat, the start whose notes this session dismissed (``Chat.starts``)."""
        self._tab_shown: tuple[int, bool] | None = None
        self._picking = False
        """This session's admin opened the picker over the conversation."""
        self._renaming = False
        self._title: ui.label | None = None
        self._conversation_shown: Conversation | None = None
        self._list_view = ConversationList(
            mode=PICK, mark="chat-pick", row_mark="chat-pick", redraw=self._redraw, can_admin=self._is_admin
        )

    def _redraw(self) -> None:
        self.wrapper.redraw()

    def _state(self, context: SessionContext) -> ChatState:
        return context.app_data[ChatState]

    def _view(self, context: SessionContext) -> ChatView | None:
        try:
            return context.data[ChatView]
        except KeyError:
            return None

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def draw(self, context: SessionContext, container: Element) -> None:
        self._context = context
        self._reset()
        state = self._state(context)
        self._principals = read_principals()
        chats = state.visible_chats(context.principal, self._principals)
        self._shown_ids = tuple(chat.id for chat in chats)
        admin = self._is_admin()
        with container:
            if not chats:
                with ui.column().classes("w-full items-center gap-2 p-3").mark("chat-none"):
                    hui.empty_state(
                        "No agent is running",
                        icon=ICON,
                        hint="Start one in the Agents editor." if admin else "An admin starts agents.",
                    )
                return
            view = self._view(context)
            selected = view.selected if view is not None else None
            chat = next((c for c in chats if c.id == selected), chats[0])
            if view is not None:
                view.selected = chat.id
            self._chat = chat
            self._conversation_shown = chat.conversation
            self._can_write = may_write(chat.profile, context)
            picking = admin and (chat.conversation is None or self._picking)
            with ui.column().classes("w-full h-full gap-0 no-wrap"):
                self._tab_row = ui.element("div").classes("w-full").mark("chat-tabs")
                self._draw_tabs(chats)
                self._draw_header(chat, admin)
                with ui.column().classes("w-full gap-0 px-3 py-1"):
                    self._where = hui.hint("").mark("chat-where")
                # The content keeps the slot's width: a wide code block or table scrolls
                # inside its own message instead of widening every line of the chat.
                self._scroll = (
                    ui.scroll_area()
                    .classes("flex-1 w-full")
                    .props('content-style="width: 100%" content-active-style="width: 100%"')
                )
                if picking:
                    with self._scroll:
                        self._draw_picker(chat)
                    self._sync()  # the header's status and buttons; _sync stops before the transcript
                    return
                with self._scroll:
                    self._list = ui.column().classes("w-full gap-2 p-3").mark("chat-transcript")
                self._footer = (
                    ui.column()
                    .classes("w-full gap-1 p-2")
                    .style("border-top: 1px solid var(--hw-border);")
                    .mark("chat-footer")
                )
        self._sync()

    def _is_admin(self) -> bool:
        return resolve_tier(self._principal()).satisfies(AccessTier.ADMIN)

    def _reset(self) -> None:
        self._chat = None
        self._can_write = False
        self._tab_row = None
        self._tabs_shown = None
        self._list = self._scroll = self._footer = None
        self._status = self._where = None
        self._controls = None
        self._controls_shown = None
        self._prompt = None
        self._views = {}
        self._footer_shown = None
        self._title = None
        self._conversation_shown = None

    def _draw_header(self, chat: Chat, admin: bool) -> None:
        """The conversation's name, the agent's tier, its status and the buttons.

        The sub-tab names the agent, so the header names the conversation. The tier
        tag is the one on the agent's row in the Agents editor.
        """
        with (
            ui.row()
            .classes("w-full items-center px-2 py-1.5 gap-1 no-wrap flex-shrink-0")
            .style(HEADER_BORDER)
            .mark("chat-header")
        ):
            ui.icon(ICON, size="16px").classes("hw-text-dim shrink-0")
            self._draw_title(chat.conversation, admin)
            tier = agent_tier(chat.profile, self._principals)
            if tier is not None:
                with hui.tag(tier.value).classes("shrink-0").mark("chat-tier"):
                    ui.tooltip(tier_text(chat.profile, tier, self._principals))
            self._status = hui.hint("").classes("shrink-0").mark("chat-status")
            self._controls = ui.row().classes("items-center gap-0 no-wrap shrink-0")

    def _draw_title(self, conversation: Conversation | None, admin: bool) -> None:
        """The conversation's name; an admin renames it in place."""
        if conversation is None:
            hui.hint("No conversation open").classes("flex-1 min-w-0 truncate").mark("chat-no-title")
            return
        if self._renaming and admin:
            field = (
                ui.input(value=conversation.title or conversation.name)
                .props(f"dense autofocus maxlength={TITLE_MAX}")
                .classes("flex-1 min-w-0 text-sm")
                .mark("chat-title-input")
            )
            field.on("keydown.enter", lambda: self._rename(conversation, str(field.value or "")))
            field.on("keydown.esc", self._stop_renaming)
            hui.icon_action(
                "check",
                tooltip="Save the name",
                on_click=lambda: self._rename(conversation, str(field.value or "")),
            ).mark("chat-title-save")
            hui.icon_action(hui.icon.close, tooltip="Keep the name", on_click=self._stop_renaming)
            return
        self._title = (
            ui.label(conversation.name)
            .classes("text-sm font-medium truncate flex-1 min-w-0")
            .mark("chat-title")
        )

    def _draw_controls(self, chat: Chat) -> None:
        """Start or stop, the picker, and the menu (rename, copy); drawn again when the agent starts or stops."""
        if self._controls is None:
            return
        self._controls.clear()
        with self._controls:
            if self._is_admin():
                if chat.alive:
                    hui.icon_action("stop", tooltip="Stop the agent", on_click=self._stop).mark("chat-stop")
                else:
                    hui.icon_action("play_arrow", tooltip="Start the agent", on_click=self._restart).mark(
                        "chat-restart"
                    )
                hui.icon_action(
                    "history",
                    tooltip="Start or continue a conversation",
                    on_click=self._toggle_picker,
                ).mark("chat-history")
            if chat.conversation is not None:
                with row_menu("chat-menu"):
                    if self._is_admin():
                        hui.menu_row(
                            "Rename",
                            icon=hui.icon.edit,
                            tooltip="Empty gives back its automatic name",
                            on_click=self._start_renaming,
                        ).mark("chat-rename")
                    hui.menu_row("Copy as Markdown", icon=hui.icon.copy, on_click=self._copy).mark(
                        "chat-copy"
                    )

    def _draw_picker(self, chat: Chat) -> None:
        """New conversation, or one of the agent's stored ones: the open project's first."""
        if self._context is None:
            return
        state = self._state(self._context)
        listing = state.conversations(chat.profile.name)
        with ui.column().classes("w-full gap-2 p-3").mark("chat-picker"):
            with ui.row().classes("w-full items-center gap-2"):
                ui.button("New conversation", icon="add", on_click=lambda: self._pick(chat, None)).props(
                    "dense no-caps"
                ).mark("chat-pick-new")
                if chat.conversation is not None:
                    ui.button("Back to the conversation", on_click=self._toggle_picker).props(
                        "flat dense no-caps"
                    ).mark("chat-pick-back")
            self._list_view.draw(
                state,
                listing,
                chat=chat,
                label=chat.profile.label,
                on_continue=lambda c: self._pick(chat, c),
            )

    def _tab_key(self, chats: list[Chat]) -> tuple[tuple[str, int, bool, str], ...]:
        return tuple((c.id, len(c.open_permissions()), c.busy, c.profile.label) for c in chats)

    def _draw_tabs(self, chats: list[Chat]) -> None:
        """One sub-tab per chat this session sees, like the graph editor's level bar."""
        if self._tab_row is None or self._chat is None:
            return
        self._tabs_shown = self._tab_key(chats)
        admin = self._is_admin()
        self._tab_row.clear()
        with self._tab_row:
            with (
                ui.tabs(value=self._chat.id, on_change=lambda e: self._select(e.value))
                .props("dense align=left")
                .classes("hw-slot-bar-tabs")
                .style("min-height: 28px;")
            ):
                for chat in chats:
                    with ui.tab(name=chat.id, label="").props("no-caps").mark(f"chat-tab-{chat.id}"):
                        with ui.row().classes("items-center gap-1 no-wrap"):
                            ui.label(chat.profile.label).classes("text-xs")
                            waiting = len(chat.open_permissions())
                            if waiting:
                                hui.count_badge(waiting, tone="warning")
                            elif chat.busy:
                                ui.spinner(size="10px")
                            if admin:
                                (
                                    ui.button(
                                        icon=hui.icon.close,
                                        on_click=lambda _e, c=chat: self._confirm_close(c),
                                    )
                                    .props("flat round dense size=xs")
                                    .classes("hw-tab-close -mr-1")
                                    .on("click.stop", lambda _e: None)
                                    .mark(f"chat-close-{chat.id}")
                                )

    def _sync(self) -> None:
        """Bring the tab up to the chat: header, new or changed entries, and the footer."""
        chat = self._chat
        if chat is None:
            return
        if self._status is not None:
            text = _STATUS_TEXT.get(chat.status, chat.status)
            self._status.set_text(text)
            self._status.set_visibility(bool(text))
        if chat.alive != self._controls_shown:
            self._draw_controls(chat)
            self._controls_shown = chat.alive
        if self._title is not None and chat.conversation is not None:
            self._title.set_text(chat.conversation.name)
        if self._list is None:
            return
        if self._where is not None:
            parts = [chat.agent_name or " ".join(chat.profile.command), f"as {chat.profile.principal}"]
            if chat.cwd is not None:
                parts.append(f"in {chat.cwd}")
            self._where.set_text(" · ".join(parts))
        added = False
        for entry in chat.entries:
            shown = self._views.get(entry.id)
            if shown is None:
                with self._list:
                    holder = ui.element("div").classes("w-full")
                self._views[entry.id] = (entry.rev, holder, self._render(entry, holder))
                added = True
            elif shown[0] != entry.rev:
                _, holder, text = shown
                if text is not None and isinstance(entry, TextEntry):
                    text.set_content(entry.text)
                else:
                    holder.clear()
                    text = self._render(entry, holder)
                self._views[entry.id] = (entry.rev, holder, text)
                added = True
        footer = (
            chat.status,
            chat.cancelling,
            chat.model,
            chat.model_refusals,  # a refused model: the menu shows the agent's model again
            chat.starts,
            len(chat.start_notes),
            self._notes_dismissed.get(chat.id),
        )
        if footer != self._footer_shown:
            self._draw_footer(chat)
            self._footer_shown = footer
        if added and self._scroll is not None:
            self._scroll.scroll_to(percent=1.0)

    def _render(self, entry: Entry, holder: ui.element) -> ui.markdown | None:
        """Draw ``entry`` into ``holder``; return the markdown element of streamed text."""
        with holder:
            if isinstance(entry, TextEntry):
                return self._render_text(entry)
            if isinstance(entry, ToolEntry):
                self._render_tool(entry)
            elif isinstance(entry, PermissionEntry):
                self._render_permission(entry)
            elif isinstance(entry, NoticeEntry):
                self._render_notice(entry)
        return None

    def _render_text(self, entry: TextEntry) -> ui.markdown | None:
        if entry.kind == USER:
            with (
                ui.column()
                .classes("w-full gap-0 rounded px-2 py-1")
                .style("background: var(--hw-bg-surface);")
                .mark("chat-user")
            ):
                hui.hint(entry.by or "You")
                ui.label(entry.text).classes("text-sm").style("white-space: pre-wrap;")
            return None
        if entry.kind == THOUGHT:
            hui.hint("Thinking")
            return _markdown(entry.text, "text-xs hw-text-dim").mark("chat-thought")
        assert entry.kind == AGENT
        return _markdown(entry.text, "text-sm").mark("chat-agent")

    def _render_tool(self, entry: ToolEntry) -> None:
        with ui.column().classes("w-full gap-0").mark("chat-tool"):
            with ui.row().classes("w-full items-center gap-1 no-wrap"):
                ui.icon(_TOOL_ICONS.get(entry.status or "", "build"), size="14px")
                ui.label(entry.title or entry.tool_call_id).classes("text-xs font-medium")
                if entry.tool_kind:
                    hui.tag(entry.tool_kind)
            if entry.raw_input is not None or entry.raw_output is not None:
                with hui.expansion_section("Details", default_open=False):
                    if entry.raw_input is not None:
                        hui.code_snippet(preview(entry.raw_input), label="Input", copyable=False)
                    if entry.raw_output is not None:
                        hui.code_snippet(preview(entry.raw_output), label="Output", copyable=False)

    def _render_permission(self, entry: PermissionEntry) -> None:
        with (
            ui.column()
            .classes("w-full gap-1 rounded p-2")
            .style("border: 1px solid var(--hw-warning);")
            .mark("chat-permission")
        ):
            with ui.row().classes("w-full items-center gap-1 no-wrap"):
                ui.icon("front_hand", size="16px")
                ui.label(entry.title).classes("text-sm font-medium")
                if entry.tool_kind:
                    hui.tag(entry.tool_kind)
            if entry.raw_input is not None:
                hui.code_snippet(preview(entry.raw_input), copyable=False)
            if entry.is_open and self._can_write:
                with ui.row().classes("w-full gap-1"):
                    for option in entry.options:
                        button = ui.button(
                            option.name,
                            on_click=lambda _e, o=option.option_id, i=entry.id: self._answer(i, o),
                        ).props("dense no-caps" + (" flat" if option.kind.startswith("reject") else ""))
                        button.mark(f"chat-option-{option.option_id}")
            elif entry.state == ANSWERED:
                by = f" by {entry.answered_by}" if entry.answered_by else ""
                hui.hint(f"Answered: {entry.chosen_name() or entry.chosen}{by}")
            elif entry.state == CANCELLED:
                hui.hint("Cancelled with the turn")
            elif entry.state == WITHDRAWN:
                hui.hint("Withdrawn by the agent")

    def _render_notice(self, entry: NoticeEntry) -> None:
        hui.subject(entry.text, tone=_NOTICE_TONES.get(entry.tone)).classes("text-xs").mark(
            f"chat-notice-{entry.tone}"
        )
        if entry.detail:
            with hui.expansion_section("The agent's log", default_open=False):
                hui.code_snippet(entry.detail, copyable=True)

    def _draw_notes(self, chat: Chat) -> None:
        """What the agent's last start found, above the prompt until this session dismisses it."""
        with hui.box(gap="gap-0").mark("chat-notes"):
            with ui.row().classes("w-full items-start no-wrap gap-1"):
                with ui.column().classes("flex-1 min-w-0 gap-0.5"):
                    for note in chat.start_notes:
                        hui.subject(note.text, tone=_NOTICE_TONES.get(note.tone)).classes(
                            "text-xs whitespace-normal break-words"
                        ).mark(f"chat-note-{note.tone}")
                hui.icon_action(
                    hui.icon.close, tooltip="Dismiss", on_click=lambda: self._dismiss_notes(chat)
                ).mark("chat-notes-dismiss")

    def _dismiss_notes(self, chat: Chat) -> None:
        self._notes_dismissed[chat.id] = chat.starts
        self._sync()

    def _draw_footer(self, chat: Chat) -> None:
        if self._footer is None:
            return
        draft = self._prompt.value if self._prompt is not None else ""
        self._footer.clear()
        with self._footer:
            if chat.start_notes and self._notes_dismissed.get(chat.id) != chat.starts:
                self._draw_notes(chat)
            if self._can_write:
                self._prompt = (
                    ui.textarea(placeholder="Ask the agent… (Ctrl+Enter sends)", value=draft)
                    .props("dense outlined autogrow")
                    .classes("w-full text-sm")
                    .mark("chat-prompt")
                )
                self._prompt.on("keydown.ctrl.enter", self._send)
                self._prompt.on("keydown.meta.enter", self._send)
            else:
                self._prompt = None
                hui.hint(LOCAL_ONLY_TEXT).mark("chat-local-only")
            with ui.row().classes("w-full items-center gap-1"):
                if self._is_admin():
                    model = chat.model
                    if model is not None and chat.status in (READY, RUNNING):
                        options = dict(model.choices)
                        if model.current not in options:  # an agent may run a model it does not list
                            options[model.current] = model.label(model.current)
                        hui.select_field(
                            options=options,
                            value=model.current,
                            label="Model",
                            on_change=lambda e: self._choose_model(str(e.value)),
                        ).mark("chat-model").tooltip(
                            "The agent's model, from its next turn on; remembered for this agent"
                        )
                ui.element("div").classes("flex-1")
                if not self._can_write:
                    return
                if chat.status == RUNNING:
                    cancel = ui.button("Cancel", on_click=self._cancel).props("flat dense no-caps")
                    cancel.mark("chat-cancel")
                    if chat.cancelling:
                        cancel.disable()
                ui.button("Send", on_click=self._send).props("dense no-caps").mark("chat-send").set_enabled(
                    chat.status == READY
                )

    def draw_tab(self, context: SessionContext, *, orientation: Any) -> None:
        """Tab interior: label, and the count of permission requests waiting."""
        label = self.wrapper.label or self.class_identity.label
        waiting, busy = self._tab_state(context)
        with ui.row().classes("items-center gap-1 no-wrap"):
            if orientation == "vertical":
                ui.icon(self.class_identity.icon).tooltip(self.class_identity.label)
            else:
                ui.icon(self.class_identity.icon, size="14px")
                ui.label(label)
            if waiting:
                hui.count_badge(waiting, tone="warning")
            elif busy:
                ui.spinner(size="12px")

    def _tab_state(self, context: SessionContext) -> tuple[int, bool]:
        state = self._state(context)
        chats = [c for c in (state.chat(i) for i in self._shown_ids) if c is not None]
        return sum(len(c.open_permissions()) for c in chats), any(c.busy for c in chats)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _principal(self) -> str | None:
        return self._context.principal if self._context is not None else None

    def _allowed(self, *, write: bool = True) -> bool:
        """Check the rules again, from the roster now; a session that lost access redraws."""
        chat, context = self._chat, self._context
        if chat is None or context is None:
            return False
        if not may_see(chat.profile, context.principal, read_principals()):
            ui.notify("You no longer have access to this agent.", type="warning")
            self.wrapper.redraw()
            return False
        if write and not may_write(chat.profile, context):
            ui.notify(LOCAL_ONLY_TEXT, type="warning")
            return False
        return True

    def _select(self, chat_id: str) -> None:
        if self._context is None or self._chat is None or chat_id == self._chat.id:
            return
        view = self._view(self._context)
        if view is not None:
            view.selected = chat_id
        self._picking = self._renaming = False
        self.wrapper.redraw()

    def _send(self) -> None:
        chat, prompt = self._chat, self._prompt
        if chat is None or prompt is None or not self._allowed():
            return
        text = str(prompt.value or "").strip()
        if not text:
            return
        try:
            chat.send(text, by=self._principal())
        except ChatBusy as exc:
            ui.notify(str(exc), type="warning")
            return
        prompt.set_value("")

    async def _copy(self) -> None:
        chat = self._chat
        if chat is None:
            return
        await hui.perform_copy(self._markdown(chat))

    @staticmethod
    def _markdown(chat: Chat) -> str:
        if chat.conversation is None:
            return ""
        return conversation_markdown(chat.conversation, chat.agent_name or chat.profile.label)

    def _cancel(self) -> None:
        if self._chat is not None and self._allowed():
            self._chat.cancel()

    def _stop(self) -> None:
        if self._chat is not None and self._is_admin():
            self._chat.stop()

    def _choose_model(self, value: str) -> None:
        chat = self._chat
        if chat is None or self._context is None or not self._is_admin():
            return
        if chat.model is not None and value == chat.model.current:
            return
        try:
            self._state(self._context).choose_model(chat.id, value, by=self._principal())
        except (ChatBusy, KeyError) as exc:
            ui.notify(f"The model was not changed: {exc}", type="warning")

    def _restart(self) -> None:
        if self._chat is None or self._context is None or not self._is_admin():
            return
        try:
            self._state(self._context).start(self._chat.id, by=self._principal())
        except Exception as exc:  # ProfileError, ChatRefused: shown, nothing started
            ui.notify(str(exc), type="warning")

    def _confirm_close(self, chat: Chat) -> None:
        if not self._is_admin():
            return
        confirm_modal(
            title=f"Close the chat with {chat.profile.label}?",
            message="Its agent stops, for everyone. The conversation stays stored: continue it from "
            "the picker when the agent starts again.",
            confirm_label="Close",
            on_confirm=lambda: self._close(chat.id),
        )

    def _toggle_picker(self) -> None:
        if not self._is_admin():
            return
        self._picking = not self._picking
        self._renaming = False
        self.wrapper.redraw()

    def _start_renaming(self) -> None:
        if self._is_admin():
            self._renaming = True
            self.wrapper.redraw()

    def _stop_renaming(self) -> None:
        self._renaming = False
        self.wrapper.redraw()

    def _rename(self, conversation: Conversation, title: str) -> None:
        if self._context is None or not self._is_admin():
            return
        try:
            self._state(self._context).rename(conversation.id, title)
        except HistoryError as exc:
            ui.notify(str(exc), type="warning")
            return
        self._stop_renaming()

    def _pick(self, chat: Chat, conversation: Conversation | None) -> None:
        """Open ``conversation`` (``None``: a new one), asking first when that interrupts or moves it."""
        if not self._is_admin():
            return
        if (
            conversation is not None
            and chat.conversation is not None
            and chat.conversation.id == conversation.id
        ):
            if chat.alive:
                self._toggle_picker()
                return
        if self._context is not None:
            confirm_open(
                self._state(self._context), chat, conversation, lambda: self._open(chat, conversation)
            )

    def _open(self, chat: Chat, conversation: Conversation | None) -> None:
        if self._context is None or not self._is_admin():
            return
        try:
            self._state(self._context).start(
                chat.id,
                by=self._principal(),
                conversation=conversation.id if conversation is not None else None,
                new=conversation is None,
            )
        except (ProfileError, ChatRefused, ChatBusy) as exc:
            ui.notify(str(exc), type="warning")
            self.wrapper.redraw()
            return
        self._picking = False
        self.wrapper.redraw()

    def _close(self, chat_id: str) -> None:
        if self._context is not None and self._is_admin():
            self._state(self._context).close(chat_id)

    def _answer(self, entry_id: str, option_id: str) -> None:
        if self._chat is None or not self._allowed():
            return
        try:
            self._chat.answer(entry_id, option_id, by=self._principal())
        except KeyError:
            ui.notify("This request was already answered.", type="info")

    # ------------------------------------------------------------------
    # Live sync
    # ------------------------------------------------------------------

    @react_on(ChatChanged)
    def _on_chat_changed(self, context: SessionContext, signal: ChatChanged) -> None:
        """Show the change in place; redraw when a chat this session sees came or went."""
        state = self._state(context)
        # The roster as read at the last redraw: streamed text must not read it 20 times a second.
        chats = state.visible_chats(context.principal, self._principals)
        ids = tuple(c.id for c in chats)
        if (
            ids != self._shown_ids
            or (self._chat is not None and state.chat(self._chat.id) is not self._chat)
            or (self._chat is not None and self._chat.conversation is not self._conversation_shown)
        ):
            self.wrapper.redraw()
        else:
            if self._chat is not None and signal.chat_id == self._chat.id:
                self._sync()
            if self._tab_key(chats) != self._tabs_shown:
                self._draw_tabs(chats)
        tab = self._tab_state(context)
        if tab != self._tab_shown:
            self._tab_shown = tab
            self.wrapper.refresh_tab_bar()

    @react_on(ConversationsChanged)
    def _on_conversations_changed(self, context: SessionContext, signal: ConversationsChanged) -> None:
        """Redraw an open picker of that agent: a conversation came, went or was renamed."""
        chat = self._chat
        if chat is None or chat.profile.name != signal.agent:
            return
        if (self._picking or chat.conversation is None) and self._is_admin():
            self.wrapper.redraw()

    @react_on(ShowChat)
    def _on_show_chat(self, context: SessionContext, signal: ShowChat) -> None:
        """Show the chat an admin just started from this session."""
        view = self._view(context)
        if view is not None:
            view.selected = signal.chat_id
        self.wrapper.redraw()

    def cleanup(self) -> None:
        self._context = None
        self._reset()


def _markdown(text: str, classes: str) -> ui.markdown:
    """An agent's Markdown, sized for the aside.

    ``hw-doc`` (core's shell, after haywire-core 0.6.8) keeps headings near body size and
    gives code blocks a surface that scrolls sideways; ``overflow-x`` keeps any other wide
    element, a table for one, inside the message.
    """
    return ui.markdown(text).classes(f"w-full {classes} hw-doc").style("overflow-x: auto; min-width: 0;")
