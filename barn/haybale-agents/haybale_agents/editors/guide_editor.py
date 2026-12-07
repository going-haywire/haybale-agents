"""GuideEditor — the agents guide: setting a machine up for agents, one Markdown page at a time.

The pages are Markdown files in the library's ``guide`` folder, ``<number>-<slug>.md``,
read in number order; each page's first ``# `` heading is its title. GitHub shows the
same files, so a link between pages is a plain relative link (``30-install.md#goose``).
In the editor such a link turns the page in place, a ``#heading`` link scrolls to it,
and a link to a web page opens in a new browser tab.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

from nicegui import ui

from haybale_agents.chat.signals import ShowGuide
from haybale_agents.states.guide_view import GuideView
from haywire.api.workbench import (
    AccessTier,
    BaseEditor,
    OpenBehavior,
    Reveal,
    SlotName,
    editor,
    hui,
    react_on,
)

if TYPE_CHECKING:
    from nicegui.element import Element

    from haywire.api.workbench import EditorWrapper, SessionContext

logger = logging.getLogger(__name__)

ICON = "menu_book"

GUIDE_DIR = Path(__file__).resolve().parent.parent / "guide"
"""The guide's pages."""

_PAGE_FILE = re.compile(r"^(\d+)-([a-z0-9-]+)\.md$")
_TITLE = re.compile(r"(?m)^# (.+)$")

MARKDOWN_EXTRAS = ["fenced-code-blocks", "tables", "header-ids"]
"""``header-ids`` gives each heading an id from its text, for ``#heading`` links."""

LINK_HANDLER = """(e) => {
  const a = e.target.closest('a');
  if (!a) return;
  const href = a.getAttribute('href') || '';
  if (/^[a-z][a-z0-9+.-]*:/i.test(href)) {
    e.preventDefault();
    window.open(href, '_blank', 'noopener');
  } else if (href.startsWith('#')) {
    e.preventDefault();
    const target = a.closest('.hw-guide-page').querySelector('[id="' + CSS.escape(href.slice(1)) + '"]');
    if (target) target.scrollIntoView({behavior: 'smooth'});
  } else if (href) {
    e.preventDefault();
    emit(href);
  }
}"""
"""Keeps every link inside the studio's tab: pages turn, headings scroll, web pages open apart."""


@dataclass(frozen=True)
class Page:
    """One page of the guide."""

    slug: str
    """The file name without its number and ``.md``: the page's name in links and signals."""
    path: Path
    title: str


def guide_pages(folder: Path = GUIDE_DIR) -> list[Page]:
    """Return the guide's pages in reading order; files not named ``<number>-<slug>.md`` are left out."""
    found: list[tuple[int, Page]] = []
    for path in folder.glob("*.md"):
        match = _PAGE_FILE.match(path.name)
        if match is None:
            continue
        text = path.read_text(encoding="utf-8")
        heading = _TITLE.search(text)
        title = heading.group(1).strip() if heading else match.group(2).replace("-", " ").capitalize()
        found.append((int(match.group(1)), Page(match.group(2), path, title)))
    return [page for _, page in sorted(found, key=lambda item: item[0])]


def resolve_link(href: str, pages: list[Page]) -> tuple[Page, str] | None:
    """Return the page and heading a relative link names (``30-install.md#goose``), or ``None``."""
    target, _, anchor = unquote(href).partition("#")
    name = Path(target).name
    for page in pages:
        if name in (page.path.name, page.slug, f"{page.slug}.md"):
            return page, anchor
    return None


def open_guide(context: SessionContext, page: str = "", anchor: str = "") -> None:
    """Open the Guide editor in ``context``'s session, at ``page`` (a slug) and ``anchor``."""
    try:
        view = context.data[GuideView]
    except KeyError:
        view = None
    if view is not None:
        view.page, view.anchor = page, anchor
    context.session.publish(Reveal(editor=GuideEditor))
    context.session.publish(ShowGuide(page=page, anchor=anchor))


@editor(
    label="Agents guide",
    icon=ICON,
    default_slot=SlotName.EDIT,
    opens=OpenBehavior.ON_CONTEXT,
    requires=AccessTier.VIEW,
    description="How to set this machine up for agents in the studio, step by step.",
)
class GuideEditor(BaseEditor):
    """The agents guide, opened from the Agents editor's guide button; close its tab when done.

    The contents on the left list the pages; the arrows at the foot of a page go to
    the one before and after. Links between pages turn the page in place, and a link to
    a web page opens in a new browser tab. The Agents editor links to the page that
    fixes a problem it shows (a program not installed, a principal missing).
    """

    def __init__(self, wrapper: EditorWrapper) -> None:
        super().__init__(wrapper)
        self._context: SessionContext | None = None
        self._page = ""
        self._anchor = ""

    def draw(self, context: SessionContext, container: Element) -> None:
        self._context = context
        view = self._view(context)
        if view is not None:
            self._page, self._anchor = view.page, view.anchor
        pages = guide_pages()
        with container:
            with ui.column().classes("w-full h-full gap-0"):
                with hui.slot_header("Agents guide", icon=ICON):
                    pass
                if not pages:
                    hui.empty_state("The guide has no pages", icon=ICON, hint=str(GUIDE_DIR)).mark(
                        "guide-empty"
                    )
                    return
                page = next((p for p in pages if p.slug == self._page), pages[0])
                index = pages.index(page)
                with ui.row().classes("w-full flex-1 min-h-0 no-wrap gap-0"):
                    with (
                        ui.column()
                        .classes("w-56 shrink-0 h-full gap-0 p-1 overflow-auto")
                        .mark("guide-contents")
                    ):
                        for number, item in enumerate(pages, start=1):
                            row = (
                                ui.row()
                                .classes(
                                    "w-full items-center no-wrap gap-1 px-2 py-1 rounded cursor-pointer"
                                )
                                .classes("hw-list-item-hover")
                                .on("click", lambda _e=None, s=item.slug: self._turn(s))
                                .mark(f"guide-to-{item.slug}")
                            )
                            with row:
                                text = hui.hint(f"{number}. {item.title}").classes("truncate")
                                if item is page:
                                    row.classes("hw-list-item-active")
                                    text.style("font-weight: 600")
                    with (
                        ui.scroll_area()
                        .classes("flex-1 h-full min-w-0")
                        .props('content-style="width: 100%" content-active-style="width: 100%"')
                    ):
                        with ui.column().classes("w-full gap-2 p-4 hw-guide-page").style("max-width: 52rem"):
                            body = ui.markdown(
                                page.path.read_text(encoding="utf-8"), extras=MARKDOWN_EXTRAS
                            ).classes("w-full")
                            body.on("click", self._on_link, js_handler=LINK_HANDLER).mark(
                                f"guide-page-{page.slug}"
                            )
                            with ui.row().classes("w-full items-center no-wrap gap-2 mt-4"):
                                if index > 0:
                                    before = pages[index - 1]
                                    ui.button(
                                        before.title,
                                        icon="arrow_back",
                                        on_click=lambda _e=None, s=before.slug: self._turn(s),
                                    ).props("flat dense no-caps").mark("guide-previous")
                                ui.space()
                                if index + 1 < len(pages):
                                    after = pages[index + 1]
                                    ui.button(
                                        after.title,
                                        on_click=lambda _e=None, s=after.slug: self._turn(s),
                                    ).props("flat dense no-caps icon-right=arrow_forward").mark("guide-next")
                if self._anchor:
                    self._scroll_to(body, self._anchor)

    def _view(self, context: SessionContext) -> GuideView | None:
        try:
            return context.data[GuideView]
        except KeyError:
            return None

    def _turn(self, slug: str, anchor: str = "") -> None:
        self._page, self._anchor = slug, anchor
        if self._context is not None:
            view = self._view(self._context)
            if view is not None:
                view.page, view.anchor = slug, anchor
        self.wrapper.redraw()

    def _on_link(self, event: object) -> None:
        href = getattr(event, "args", None)
        if isinstance(href, list):
            href = href[0] if href else None
        if not isinstance(href, str):
            return
        found = resolve_link(href, guide_pages())
        if found is None:
            logger.warning("Agents guide: a link to %r names no page of the guide", href)
            return
        page, anchor = found
        self._turn(page.slug, anchor)

    @staticmethod
    def _scroll_to(body: ui.markdown, anchor: str) -> None:
        """Scroll the page to heading ``anchor`` once it is in the browser."""
        script = (
            f"setTimeout(() => getHtmlElement({body.id})?.querySelector('[id=\"' + CSS.escape({anchor!r}) "
            "+ '\"]')?.scrollIntoView(), 100)"
        )
        try:
            ui.run_javascript(script)
        except (RuntimeError, AttributeError):
            pass  # no browser to scroll (a test's simulated page)

    @react_on(ShowGuide)
    def _on_show_guide(self, context: SessionContext, signal: ShowGuide) -> None:
        """Turn to the page another editor asked for, in this session."""
        self._turn(signal.page, signal.anchor)

    def cleanup(self) -> None:
        self._context = None
