"""GuideView — which page of the agents guide this session's Guide editor shows."""

from __future__ import annotations

from haywire.api.workbench import SessionState, state


@state(label="Guide view", description="The page of the agents guide this session's Guide editor shows")
class GuideView(SessionState):
    """The guide page a session reads; a link from the Agents editor sets it before opening the guide."""

    def __init__(self) -> None:
        super().__init__()
        self.page: str = ""
        """The page's slug (its file name without the number and ``.md``); empty: the first page."""
        self.anchor: str = ""
        """A heading on the page to scroll to (its id); empty: the top."""
