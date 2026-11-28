"""ChatEditor — a chat with an agent, in the ASIDE slot.

One tab, for admins only until agents can be shown by tier. It shows the shared
chat of ``ChatState``: the agent's answer as it streams, its tool calls with their
status, and its permission requests as cards with the agent's own options, which
wait for a person. Changes reach every session in place; only a change of profile
redraws the whole tab. The tab's badge counts the permission requests waiting.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nicegui import ui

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
from haybale_agents.chat.signals import ChatChanged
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
    transcript_markdown,
)
from haybale_agents.states.chat_state import SHARED_CHAT, ChatState
from haywire.api.workbench import AccessTier, BaseEditor, SlotName, editor, hui, react_on

if TYPE_CHECKING:
    from nicegui.element import Element

    from haywire.api.workbench import EditorWrapper, SessionContext

ICON = "forum"

EXAMPLE_PROFILE = """[agents.opencode]
label = "OpenCode"
command = ["opencode", "acp"]
principal = "chat-opencode"   # a roster agent principal
env = []                      # names of variables to pass through"""

_STATUS_TEXT = {
    STOPPED: "Stopped",
    STARTING: "Starting…",
    READY: "Ready",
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
    description="Chat with an agent; it reaches the studio through the Farmhand bridge.",
    requires=AccessTier.ADMIN,
)
class ChatEditor(BaseEditor):
    """Talk to the agent of the profiles file; it acts in the studio as its own agent principal.

    *Send* starts the agent if it is not running. While it works, *Cancel* asks it
    to stop. When it asks for permission, a card shows the options it offers;
    nothing is answered for you. The copy button in the header puts the whole
    conversation on the clipboard as Markdown. The agent's own tools (shell, files, web) are the
    harness's: the chat shows what the agent reports, but cannot stop what it does
    outside the studio.
    """

    def __init__(self, wrapper: EditorWrapper) -> None:
        super().__init__(wrapper)
        self._context: SessionContext | None = None
        self._chat: Chat | None = None
        self._list: ui.column | None = None
        self._scroll: ui.scroll_area | None = None
        self._footer: ui.element | None = None
        self._status: ui.label | None = None
        self._where: ui.label | None = None
        self._prompt: ui.textarea | None = None
        self._views: dict[str, tuple[int, ui.element, ui.markdown | None]] = {}
        self._footer_shown: tuple[str, bool] | None = None
        self._tab_shown: tuple[int, bool] | None = None

    def _state(self, context: SessionContext) -> ChatState:
        return context.app_data[ChatState]

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def draw(self, context: SessionContext, container: Element) -> None:
        self._context = context
        self._reset()
        state = self._state(context)
        with container:
            try:
                chat = state.shared_chat()
            except ProfileError as exc:
                with ui.column().classes("w-full items-center gap-2 p-3"):
                    hui.empty_state("The agent profile has a problem", icon=ICON, hint=str(exc))
                    self._reread_button()
                return
            if chat is None:
                with ui.column().classes("w-full items-center gap-2 p-3"):
                    hui.empty_state(
                        "No agent profile",
                        icon=ICON,
                        hint=f"Write one into {state.profiles_path}.",
                    )
                    hui.code_snippet(EXAMPLE_PROFILE, label="For example")
                    self._reread_button()
                return
            self._chat = chat
            with ui.column().classes("w-full h-full gap-0 no-wrap"):
                with hui.panel_header(chat.profile.label, icon=ICON):
                    self._status = hui.hint("").classes("ml-auto").mark("chat-status")
                    hui.icon_action(
                        hui.icon.copy, tooltip="Copy the conversation as Markdown", on_click=self._copy
                    ).mark("chat-copy")
                with ui.column().classes("w-full gap-0 px-3 py-1"):
                    self._where = hui.hint("").mark("chat-where")
                    if context.principal is None:
                        hui.warning_label(
                            "Authentication is off: the agent can use every studio tool, "
                            "whatever principal its profile names."
                        ).mark("chat-auth-off")
                self._scroll = ui.scroll_area().classes("flex-1 w-full")
                with self._scroll:
                    self._list = ui.column().classes("w-full gap-2 p-3").mark("chat-transcript")
                self._footer = (
                    ui.column()
                    .classes("w-full gap-1 p-2")
                    .style("border-top: 1px solid var(--hw-border);")
                    .mark("chat-footer")
                )
        self._sync()

    def _reread_button(self) -> None:
        hui.button("Read the file again", icon="refresh", on_click=self.wrapper.redraw).mark("chat-reread")

    def _reset(self) -> None:
        self._chat = None
        self._list = self._scroll = self._footer = None
        self._status = self._where = None
        self._prompt = None
        self._views = {}
        self._footer_shown = None

    def _sync(self) -> None:
        """Bring the tab up to the chat: header, new or changed entries, and the footer."""
        chat = self._chat
        if chat is None or self._list is None:
            return
        if self._status is not None:
            self._status.set_text(_STATUS_TEXT.get(chat.status, chat.status))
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
        footer = (chat.status, chat.cancelling)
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
            return ui.markdown(entry.text).classes("w-full text-xs hw-text-dim").mark("chat-thought")
        assert entry.kind == AGENT
        return ui.markdown(entry.text).classes("w-full text-sm").mark("chat-agent")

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
            if entry.is_open:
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

    def _draw_footer(self, chat: Chat) -> None:
        if self._footer is None:
            return
        draft = self._prompt.value if self._prompt is not None else ""
        self._footer.clear()
        with self._footer:
            self._prompt = (
                ui.textarea(placeholder="Ask the agent… (Ctrl+Enter sends)", value=draft)
                .props("dense outlined autogrow")
                .classes("w-full text-sm")
                .mark("chat-prompt")
            )
            self._prompt.on("keydown.ctrl.enter", self._send)
            self._prompt.on("keydown.meta.enter", self._send)
            with ui.row().classes("w-full items-center gap-1"):
                if chat.alive:
                    ui.button("Stop agent", on_click=self._stop).props("flat dense no-caps").mark(
                        "chat-stop"
                    ).tooltip("End the agent's process")
                ui.element("div").classes("flex-1")
                if chat.status == RUNNING:
                    cancel = ui.button("Cancel", on_click=self._cancel).props("flat dense no-caps")
                    cancel.mark("chat-cancel")
                    if chat.cancelling:
                        cancel.disable()
                ui.button("Send", on_click=self._send).props("dense no-caps").mark("chat-send").set_enabled(
                    chat.status in (READY, STOPPED, FAILED)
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
        chat = self._state(context).chat(SHARED_CHAT)
        if chat is None:
            return 0, False
        return len(chat.open_permissions()), chat.busy

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _principal(self) -> str | None:
        return self._context.principal if self._context is not None else None

    def _send(self) -> None:
        chat, prompt = self._chat, self._prompt
        if chat is None or prompt is None:
            return
        text = str(prompt.value or "").strip()
        if not text:
            return
        try:
            if chat.status in (STOPPED, FAILED):
                chat.start(by=self._principal(), then_send=text)
            else:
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
        agent = chat.agent_name or chat.profile.label
        return transcript_markdown(chat.entries, agent=agent, title=f"Chat with {agent}")

    def _cancel(self) -> None:
        if self._chat is not None:
            self._chat.cancel()

    def _stop(self) -> None:
        if self._chat is not None:
            self._chat.stop()

    def _answer(self, entry_id: str, option_id: str) -> None:
        if self._chat is None:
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
        """Show the change in place; redraw only when the tab shows no chat yet."""
        if signal.chat_id != SHARED_CHAT:
            return
        if self._chat is None or self._state(context).chat(SHARED_CHAT) is not self._chat:
            self.wrapper.redraw()
        else:
            self._sync()
        tab = self._tab_state(context)
        if tab != self._tab_shown:
            self._tab_shown = tab
            self.wrapper.refresh_tab_bar()

    def cleanup(self) -> None:
        self._context = None
        self._reset()
