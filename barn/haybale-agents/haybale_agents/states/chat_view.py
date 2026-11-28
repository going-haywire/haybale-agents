"""ChatView — which chat this session's chat editor shows."""

from __future__ import annotations

from haywire.api.workbench import SessionState, state


@state(label="Chat view", description="The chat this session's chat editor shows")
class ChatView(SessionState):
    """The chat a session looks at; the Agents editor sets it when an admin starts an agent."""

    def __init__(self) -> None:
        super().__init__()
        self.selected: str | None = None
        """The id of the chat shown, or ``None`` for the first one the session may see."""
