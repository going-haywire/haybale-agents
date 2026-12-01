"""GuideEditor: the guide's pages, their links, and turning pages in a simulated page."""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator
from pathlib import Path
from types import SimpleNamespace

import pytest
from nicegui.testing import User
from nicegui.testing.user_simulation import user_simulation

from chat_support import FakeRoster, scripted_profile_toml
from editor_support import backends, make_context, make_state, open_editors
from haybale_agents.chat.signals import ShowGuide
from haybale_agents.editors.agents_editor import AgentsEditor, heading_id
from haybale_agents.editors.guide_editor import GUIDE_DIR, GuideEditor, guide_pages, resolve_link
from haybale_agents.states.chat_state import ChatState
from haybale_agents.states.guide_view import GuideView
from haywire.api.workbench import AccessTier, OpenBehavior, Reveal, SlotName

pytestmark = [pytest.mark.unit, pytest.mark.timeout(60)]

_LINK = re.compile(r"\]\(([^)\s]+)\)")
_HEADING = re.compile(r"(?m)^#{1,6} (.+)$")


@pytest.fixture(params=backends())
def anyio_backend(request: pytest.FixtureRequest) -> object:
    return request.param


@pytest.fixture
async def user() -> AsyncGenerator[User, None]:
    async with user_simulation() as u:
        yield u


def test_identity_opens_one_closable_tab_in_the_main_slot_for_everyone() -> None:
    identity = GuideEditor.class_identity
    assert identity.default_slot is SlotName.EDIT
    assert identity.opens is OpenBehavior.ON_CONTEXT
    assert identity.requires is AccessTier.VIEW


def test_the_pages_come_in_number_order_with_their_first_heading_as_title() -> None:
    pages = guide_pages()
    assert [p.slug for p in pages][:3] == ["what-you-get", "choose-a-harness", "install-and-sign-in"]
    assert pages[0].title == "What you get"
    assert all(p.path.parent == GUIDE_DIR for p in pages)


def test_files_not_named_as_pages_are_left_out(tmp_path: Path) -> None:
    (tmp_path / "20-second.md").write_text("# Second\n", encoding="utf-8")
    (tmp_path / "10-first.md").write_text("no heading\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Not a page\n", encoding="utf-8")
    pages = guide_pages(tmp_path)
    assert [(p.slug, p.title) for p in pages] == [("first", "First"), ("second", "Second")]


def test_every_link_between_pages_names_a_page_and_one_of_its_headings() -> None:
    pages = guide_pages()
    headings = {
        p.slug: {heading_id(h) for h in _HEADING.findall(p.path.read_text(encoding="utf-8"))} for p in pages
    }
    for page in pages:
        for href in _LINK.findall(page.path.read_text(encoding="utf-8")):
            if re.match(r"^[a-z][a-z0-9+.-]*:", href):
                continue
            if href.startswith("#"):
                assert href[1:] in headings[page.slug], f"{page.path.name}: {href}"
                continue
            found = resolve_link(href, pages)
            assert found is not None, f"{page.path.name}: {href} names no page"
            target, anchor = found
            assert not anchor or anchor in headings[target.slug], f"{page.path.name}: {href}"


def test_the_agents_editors_links_name_headings_of_the_guide() -> None:
    pages = {p.slug: p for p in guide_pages()}
    install = pages["install-and-sign-in"].path.read_text(encoding="utf-8")
    ids = {heading_id(h) for h in _HEADING.findall(install)}
    assert {"opencode", "claude-code", "codex", "goose"} <= ids
    add = pages["add-the-agent"].path.read_text(encoding="utf-8")
    assert "create-its-principal" in {heading_id(h) for h in _HEADING.findall(add)}


def test_a_link_resolves_by_file_name_or_slug() -> None:
    pages = guide_pages()
    page, anchor = resolve_link("30-install-and-sign-in.md#claude-code", pages) or (None, "")
    assert page is not None and page.slug == "install-and-sign-in" and anchor == "claude-code"
    assert resolve_link("install-and-sign-in", pages) is not None
    assert resolve_link("99-nowhere.md", pages) is None


@pytest.fixture
def state(chat_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ChatState:
    return make_state(tmp_path, scripted_profile_toml("lost", "chat-missing"), monkeypatch)


@pytest.mark.anyio
async def test_the_editor_shows_the_first_page_and_turns_pages(user: User, state: ChatState) -> None:
    context = make_context(state, "vic")
    _bus, (guide,) = await open_editors(user, state, context, GuideEditor)
    await user.should_see(marker="guide-page-what-you-get")
    await user.should_see(marker="guide-contents")
    user.find(marker="guide-next").click()
    await user.should_see(marker="guide-page-choose-a-harness")
    assert context.data[GuideView].page == "choose-a-harness"
    user.find(marker="guide-previous").click()
    await user.should_see(marker="guide-page-what-you-get")
    user.find(marker="guide-to-where-it-starts").click()
    await user.should_see(marker="guide-page-where-it-starts")
    guide._on_link(SimpleNamespace(args="30-install-and-sign-in.md#goose"))
    await user.should_see(marker="guide-page-install-and-sign-in")
    assert context.data[GuideView].anchor == "goose"


@pytest.mark.anyio
async def test_another_editor_turns_it_to_a_page(user: User, state: ChatState) -> None:
    context = make_context(state, "vic")
    bus, _ = await open_editors(user, state, context, GuideEditor)
    bus.publish(ShowGuide(page="what-stays-unsafe"))
    await user.should_see(marker="guide-page-what-stays-unsafe")


@pytest.mark.anyio
async def test_the_agents_editor_opens_the_guide_where_it_helps(
    user: User, state: ChatState, roster: FakeRoster
) -> None:
    context = make_context(state, "ada")
    bus, _ = await open_editors(user, state, context, AgentsEditor)
    user.find(marker="agent-guide").click()
    assert any(isinstance(s, Reveal) and s.editor is GuideEditor for s in bus.published)
    user.find(marker="agent-problem-guide-lost").click()
    shown = [s for s in bus.published if isinstance(s, ShowGuide)][-1]
    assert (shown.page, shown.anchor) == ("add-the-agent", "create-its-principal")
    assert context.data[GuideView].page == "add-the-agent"
