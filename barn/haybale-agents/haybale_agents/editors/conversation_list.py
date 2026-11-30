"""The list of an agent's stored conversations, drawn in two places.

The Chat editor's picker shows it to choose one: a click on a row continues it. The
Agents editor shows it under each agent's row to manage them: continue, copy the
transcript, rename and delete, per conversation. Both list the open project's
conversations first, with *Show all* for the others, and say what the folder holds
that it cannot show. The Agents editor also lists, for copy and delete only, the
conversations whose agent profile is gone (removed from the file by hand).

Every act here is an admin's; the editors that draw the list are admin-only, or
draw it for admins alone.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from nicegui import ui

from haybale_agents.chat.history import TITLE_MAX, Conversation, HistoryError, Listing
from haybale_agents.chat.transcript import transcript_markdown
from haywire.api.workbench import confirm_modal, hui

if TYPE_CHECKING:
    from haybale_agents.chat.profiles import AgentProfile
    from haybale_agents.chat.session import Chat
    from haybale_agents.editors.agents_editor import AgentsEditor
    from haybale_agents.states.chat_state import ChatState

PICK = "pick"
"""The chat's picker: a click on a row continues the conversation."""
MANAGE = "manage"
"""Under an agent's row: continue, copy, rename and delete."""
LEFTOVER = "leftover"
"""Conversations whose agent profile is gone: copy and delete."""
LEFTOVER_KEY = ""
"""``ConversationsSection``'s key of the leftovers: no profile is named ``""``."""


class ConversationList:
    """One list of stored conversations, with what this session chose in it.

    Args:
        mode: ``PICK``, ``MANAGE`` or ``LEFTOVER``.
        mark: The prefix of the list's own markers (``<mark>-all``, ``-newer``, ``-unreadable``).
        row_mark: The prefix of each row's markers (``<row_mark>-<id>``, ``-delete-<id>``, …).
        redraw: Redraws the editor that holds the list.
        can_admin: Whether this session may act; checked again at every act.
    """

    def __init__(
        self,
        *,
        mode: str,
        mark: str,
        row_mark: str,
        redraw: Callable[[], None],
        can_admin: Callable[[], bool],
    ) -> None:
        self.mode = mode
        self.mark = mark
        self.row_mark = row_mark
        self._redraw = redraw
        self._can_admin = can_admin
        self.show_all = False
        """The conversations of other projects are listed too."""
        self.renaming: str | None = None
        """The conversation whose name is being edited in place."""

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------

    def draw(
        self,
        state: ChatState,
        listing: Listing,
        *,
        chat: Chat | None,
        label: str,
        on_continue: Callable[[Conversation], None] | None = None,
    ) -> None:
        """Draw ``listing``'s conversations, the open project's first.

        Args:
            state: The chat state the acts go to.
            listing: What to show.
            chat: The agent's chat, if it has one: its conversation is marked *open*.
            label: The agent's label, as the delete question names it.
            on_continue: Continues a conversation (``PICK`` and ``MANAGE``).
        """
        project = state.current_project()
        here = [c for c in listing.conversations if c.project == project]
        elsewhere = [c for c in listing.conversations if c.project != project]
        if not listing.conversations:
            hui.hint("No conversation with this agent is stored yet.")
        elif here or not elsewhere:
            hui.hint("Continue a conversation of this project:" if self.mode == PICK else "Of this project:")
        for conversation in here:
            self._draw_row(
                state, conversation, chat=chat, label=label, on_continue=on_continue, elsewhere=False
            )
        if elsewhere:
            if self.show_all:
                hui.hint("Of other projects:")
                for conversation in elsewhere:
                    self._draw_row(
                        state, conversation, chat=chat, label=label, on_continue=on_continue, elsewhere=True
                    )
            else:
                ui.button(
                    f"Show all ({len(elsewhere)} of other projects)", on_click=self._toggle_show_all
                ).props("flat dense no-caps").mark(f"{self.mark}-all")
        if listing.newer:
            hui.hint(f"{listing.newer} stored by a newer haybale-agents: kept, and not shown here.").mark(
                f"{self.mark}-newer"
            )
        if listing.set_aside:
            folder = listing.set_aside[0].parent
            warning(
                f"{len(listing.set_aside)} conversation file(s) could not be read and were set aside, "
                f"in {folder}."
            ).mark(f"{self.mark}-unreadable")

    def _draw_row(
        self,
        state: ChatState,
        conversation: Conversation,
        *,
        chat: Chat | None,
        label: str,
        on_continue: Callable[[Conversation], None] | None,
        elsewhere: bool,
    ) -> None:
        cid = conversation.id
        is_open = chat is not None and chat.conversation is not None and chat.conversation.id == cid
        row = ui.row().classes("w-full items-center gap-1 no-wrap px-2 py-1 rounded hw-list-item-hover")
        if self.mode == PICK and on_continue is not None:
            row.classes("cursor-pointer").on("click", lambda _e, c=conversation: on_continue(c))
        with row.mark(f"{self.row_mark}-{cid}"):
            if self.renaming == cid and self.mode == MANAGE:
                self._draw_rename(state, conversation)
                return
            with ui.column().classes("flex-1 min-w-0 gap-0"):
                ui.label(conversation.name).classes("text-sm truncate w-full").mark(
                    f"{self.row_mark}-name-{cid}"
                )
                details = [when(conversation.updated_at)]
                if self.mode == LEFTOVER:
                    details.append(f"with {conversation.agent}")
                if elsewhere and conversation.project:
                    details.append(f"in {Path(conversation.project).name}")
                hui.hint(" · ".join(details))
            if is_open:
                hui.tag("open", color="positive").mark(f"{self.row_mark}-open-{cid}")
            if self.mode != PICK:
                _action(
                    hui.icon.copy, "Copy the transcript as Markdown", lambda c=conversation: self._copy(c)
                ).mark(f"{self.row_mark}-copy-{cid}")
            if self.mode == MANAGE:
                _action(
                    hui.icon.edit,
                    "Rename; empty gives back its automatic name",
                    lambda c=conversation: self._start_renaming(c),
                ).mark(f"{self.row_mark}-rename-{cid}")
            _action(
                hui.icon.delete,
                "Delete this conversation, for everyone",
                lambda c=conversation: self._confirm_delete(state, c, chat=chat, label=label),
            ).mark(f"{self.row_mark}-delete-{cid}")
            if self.mode == MANAGE and on_continue is not None:
                _action(
                    "play_arrow",
                    "Show its chat"
                    if is_open and chat is not None and chat.alive
                    else "Continue it in its chat",
                    lambda c=conversation: on_continue(c),
                ).mark(f"{self.row_mark}-continue-{cid}")

    def _draw_rename(self, state: ChatState, conversation: Conversation) -> None:
        cid = conversation.id
        field = (
            ui.input(value=conversation.title or conversation.name)
            .props(f"dense autofocus maxlength={TITLE_MAX}")
            .classes("flex-1 text-sm")
            .mark(f"{self.row_mark}-title-input-{cid}")
        )
        field.on("keydown.enter", lambda: self._rename(state, conversation, str(field.value or "")))
        field.on("keydown.esc", self._stop_renaming)
        hui.icon_action(
            "check",
            tooltip="Save the name",
            on_click=lambda: self._rename(state, conversation, str(field.value or "")),
        ).mark(f"{self.row_mark}-title-save-{cid}")
        hui.icon_action(hui.icon.close, tooltip="Keep the name", on_click=self._stop_renaming)

    # ------------------------------------------------------------------
    # Acts
    # ------------------------------------------------------------------

    def _toggle_show_all(self) -> None:
        self.show_all = not self.show_all
        self._redraw()

    def _start_renaming(self, conversation: Conversation) -> None:
        if self._can_admin():
            self.renaming = conversation.id
            self._redraw()

    def _stop_renaming(self) -> None:
        self.renaming = None
        self._redraw()

    def _rename(self, state: ChatState, conversation: Conversation, title: str) -> None:
        if not self._can_admin():
            return
        try:
            state.rename(conversation.id, title)
        except HistoryError as exc:
            ui.notify(str(exc), type="warning")
            return
        self._stop_renaming()

    async def _copy(self, conversation: Conversation) -> None:
        await hui.perform_copy(
            conversation_markdown(conversation, conversation.agent_name or conversation.agent)
        )

    def _confirm_delete(
        self, state: ChatState, conversation: Conversation, *, chat: Chat | None, label: str
    ) -> None:
        if not self._can_admin():
            return

        def delete() -> None:
            if not self._can_admin():
                return
            try:
                state.delete_conversation(conversation.id)
            except HistoryError as exc:
                ui.notify(str(exc), type="warning")
            if self.renaming == conversation.id:
                self.renaming = None
            self._redraw()

        confirm_delete(conversation, chat=chat, label=label, on_confirm=delete)


class ConversationsSection:
    """The Agents editor's conversation lines: ``▸ n conversations`` under each agent's row.

    A line unfolds the agent's list (``MANAGE``); a line after the last agent unfolds
    the conversations whose profile is gone (``LEFTOVER``). LLM endpoints have no
    conversations and get no line. What is unfolded is this session's.
    """

    def __init__(self, editor: AgentsEditor) -> None:
        self.editor = editor
        self.unfolded: set[str] = set()
        """The agents whose list is unfolded; ``LEFTOVER_KEY`` for the leftovers."""
        self._lists: dict[str, ConversationList] = {}
        self._counts: dict[str, int] = {}
        """Per agent (and ``LEFTOVER_KEY``): the count the last drawing showed."""

    def _admin(self) -> bool:
        context = self.editor._context
        return context is not None and context.can_admin()

    def _list(self, key: str, mode: str) -> ConversationList:
        found = self._lists.get(key)
        if found is None:
            mark = "agent-conversations-leftover" if key == LEFTOVER_KEY else f"agent-conversations-{key}"
            found = ConversationList(
                mode=mode,
                mark=mark,
                row_mark="conv",
                redraw=self.editor.wrapper.redraw,
                can_admin=self._admin,
            )
            self._lists[key] = found
        return found

    def begin(self) -> None:
        """Start a drawing: the counts are those it shows."""
        self._counts = {}

    def draw_line(self, state: ChatState, profile: AgentProfile) -> None:
        """Draw agent ``profile``'s line, and its list when unfolded; nothing when it has none stored."""
        name = profile.name
        listing = state.conversations(name)
        count = len(listing.conversations)
        self._counts[name] = count
        if not count and not listing.newer:
            self.unfolded.discard(name)
            return
        unfolded = name in self.unfolded
        self._draw_toggle(name, count_text(count), unfolded, f"agent-conversations-{name}")
        if not unfolded:
            return
        with ui.column().classes("w-full gap-0 pl-4").mark(f"agent-conversation-list-{name}"):
            self._list(name, MANAGE).draw(
                state,
                listing,
                chat=state.chat(name),
                label=profile.label,
                on_continue=lambda c: self._continue(state, name, c),
            )

    def draw_leftovers(self, state: ChatState, profiles: list[AgentProfile]) -> None:
        """Draw the line of conversations whose agent profile is gone, if there are any."""
        names = {p.name for p in profiles}
        listing = state.conversations()
        listing.conversations = [c for c in listing.conversations if c.agent not in names]
        listing.newer = 0  # the agent of a newer file is not known here
        listing.set_aside = []  # the agents' own lists say so
        count = len(listing.conversations)
        self._counts[LEFTOVER_KEY] = count
        if not count:
            self.unfolded.discard(LEFTOVER_KEY)
            return
        unfolded = LEFTOVER_KEY in self.unfolded
        with ui.column().classes("w-full gap-0 px-2 py-1"):
            self._draw_toggle(
                LEFTOVER_KEY,
                f"{count_text(count)} of deleted agents",
                unfolded,
                "agent-conversations-leftover",
            )
            if unfolded:
                with ui.column().classes("w-full gap-0 pl-4").mark("agent-conversation-list-leftover"):
                    self._list(LEFTOVER_KEY, LEFTOVER).draw(state, listing, chat=None, label="its agent")

    def _draw_toggle(self, key: str, text: str, unfolded: bool, mark: str) -> None:
        with (
            ui.row()
            .classes("items-center gap-0 no-wrap cursor-pointer")
            .on("click", lambda _e: self._toggle(key))
            .mark(mark)
        ):
            ui.icon("expand_more" if unfolded else "chevron_right", size="16px").classes("hw-text-dim")
            hui.hint(text).mark(f"{mark}-text")

    def _toggle(self, key: str) -> None:
        if key in self.unfolded:
            self.unfolded.discard(key)
        else:
            self.unfolded.add(key)
        self.editor.wrapper.redraw()

    def _continue(self, state: ChatState, name: str, conversation: Conversation) -> None:
        """Continue ``conversation`` in its agent's chat, asking first as the picker does."""
        if not self._admin():
            return
        chat = state.chat(name)
        if (
            chat is not None
            and chat.alive
            and chat.conversation is not None
            and chat.conversation.id == conversation.id
        ):
            self.editor._show(name)
            return

        def open_it() -> None:
            if not self._admin():
                return
            try:
                state.start(name, by=self.editor._principal(), conversation=conversation.id)
            except Exception as exc:  # ProfileError, ChatRefused, ChatBusy: shown, nothing started
                ui.notify(str(exc), type="warning")
                self.editor.wrapper.redraw()
                return
            self.editor._show(name)
            self.editor.wrapper.redraw()

        confirm_open(state, chat, conversation, open_it)

    def changed(self, state: ChatState, agent: str) -> bool:
        """Return whether ``ConversationsChanged`` for ``agent`` changes what the editor shows.

        An unfolded list, or a count, that changed; never while a name is being edited
        in place (the rename redraws when it is saved).
        """
        if any(lst.renaming is not None for lst in self._lists.values()):
            return False
        if agent in self.unfolded or LEFTOVER_KEY in self.unfolded:
            return True
        if agent in self._counts:
            return len(state.conversations(agent).conversations) != self._counts[agent]
        return True  # a leftover's agent: the leftover count may have changed


# ----------------------------------------------------------------------
# Shared by the picker and the Agents editor
# ----------------------------------------------------------------------


def confirm_delete(
    conversation: Conversation, *, chat: Chat | None, label: str, on_confirm: Callable[[], None]
) -> None:
    """Ask before deleting ``conversation``; an agent showing it stops first."""
    is_open = chat is not None and chat.conversation is not None and chat.conversation.id == conversation.id
    stops = " Its agent stops." if is_open and chat is not None and chat.alive else ""
    confirm_modal(
        title=f"Delete {conversation.name}?",
        message=f"The conversation is gone for everyone who sees {label}.{stops} "
        "The agent's own copy of its session, in the agent's data, stays.",
        confirm_label="Delete",
        danger=True,
        on_confirm=on_confirm,
    )


def confirm_open(
    state: ChatState,
    chat: Chat | None,
    conversation: Conversation | None,
    on_open: Callable[[], None],
) -> None:
    """Call ``on_open``, asking first when that stops a running turn or moves the conversation.

    ``conversation`` ``None`` is a new one. The questions: a turn of ``chat`` is
    running or waits on a permission request; the conversation was had in another
    project than the open one.
    """
    questions = []
    if chat is not None and (chat.busy or chat.open_permissions()):
        questions.append("A turn is running; it stops.")
    project = state.current_project()
    if conversation is not None and conversation.project and conversation.project != project:
        here = Path(project).name if project else "no project"
        questions.append(
            f"It was had in the project {Path(conversation.project).name}; the agent now works on {here}."
        )
    if not questions:
        on_open()
        return
    name = conversation.name if conversation is not None else "a new conversation"
    confirm_modal(
        title=f"Open {name}?",
        message=" ".join(questions),
        confirm_label="Open",
        on_confirm=on_open,
    )


def conversation_markdown(conversation: Conversation, agent: str) -> str:
    """Return ``conversation`` as Markdown, headed by its name; ``agent`` heads the agent's answers."""
    return transcript_markdown(
        conversation.entries, agent=agent, title=f"{conversation.name} · chat with {agent}"
    )


def count_text(count: int) -> str:
    """Return ``count`` conversations in words."""
    return f"{count} conversation{'s' if count != 1 else ''}"


def warning(text: str) -> ui.label:
    """A warning line that wraps (``hui.warning_label`` is padded and truncates)."""
    return hui.hint(text).classes("w-full").style("color: var(--hw-warning) !important;")


def when(stamp: str) -> str:
    """Return a stored time as the lists show it: today, yesterday, or the date."""
    try:
        moment = datetime.fromisoformat(stamp).astimezone()
    except ValueError:
        return stamp
    days = (datetime.now().astimezone().date() - moment.date()).days
    if days == 0:
        return f"today {moment:%H:%M}"
    if days == 1:
        return f"yesterday {moment:%H:%M}"
    return f"{moment:%d %b %Y}"


def _action(icon: str, tooltip: str, on_click: Callable[[], object]) -> ui.element:
    """A row's icon action; its click does not reach the row."""
    return hui.icon_action(icon, tooltip=tooltip, on_click=on_click).on("click.stop", lambda _e: None)
