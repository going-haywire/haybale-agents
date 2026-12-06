"""Who sees an agent, who may write to it, and whether it may start (design round 2, 2.3)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from chat_support import FakeRoster, scripted_profile
from haybale_agents.chat.access import (
    OPEN_NEEDS,
    agent_tier,
    is_local_session,
    may_see,
    may_write,
    open_needs_text,
    principal_problem,
    read_principals,
)
from haywire.api.workbench import AccessTier

pytestmark = [pytest.mark.unit]


def test_with_authentication_off_every_agent_is_visible_and_may_start() -> None:
    profile = scripted_profile(principal="anyone")
    assert read_principals() is None
    assert principal_problem(profile, None) is None
    assert agent_tier(profile, None) is AccessTier.ADMIN
    assert may_see(profile, None, None)


@pytest.mark.parametrize(
    ("principal", "sandboxed", "tier"),
    [
        ("chat-view", True, AccessTier.VIEW),
        ("chat-view", False, AccessTier.ADMIN),
        ("chat-edit", False, AccessTier.ADMIN),
        ("chat-admin", True, AccessTier.ADMIN),
        ("chat-admin", False, AccessTier.ADMIN),
    ],
)
def test_an_agent_counts_as_its_principal_and_as_admin_when_open(
    roster: FakeRoster, principal: str, sandboxed: bool, tier: AccessTier
) -> None:
    profile = scripted_profile(principal=principal, sandboxed=sandboxed)
    assert agent_tier(profile, read_principals()) is tier


@pytest.mark.parametrize(
    ("user", "sees_view_agent", "sees_open_agent", "sees_admin_agent"),
    [
        ("vic", True, False, False),
        ("otto", True, False, False),
        ("eve", True, False, False),
        ("ada", True, True, True),
    ],
)
def test_a_user_sees_the_agents_whose_tier_theirs_reaches(
    roster: FakeRoster, user: str, sees_view_agent: bool, sees_open_agent: bool, sees_admin_agent: bool
) -> None:
    principals = read_principals()
    view_agent = scripted_profile(principal="chat-view", sandboxed=True)
    open_agent = scripted_profile(principal="chat-view", sandboxed=False)
    admin_agent = scripted_profile(principal="chat-admin", sandboxed=True)
    assert may_see(view_agent, user, principals) is sees_view_agent
    assert may_see(open_agent, user, principals) is sees_open_agent
    assert may_see(admin_agent, user, principals) is sees_admin_agent


@pytest.mark.parametrize(
    ("principal", "starts"), [("chat-view", False), ("chat-edit", False), ("chat-admin", True)]
)
def test_an_open_agent_starts_only_with_an_admin_principal(
    roster: FakeRoster, principal: str, starts: bool
) -> None:
    principals = read_principals()
    assert principal_problem(scripted_profile(principal=principal, sandboxed=True), principals) is None
    problem = principal_problem(scripted_profile(principal=principal, sandboxed=False), principals)
    if starts:
        assert problem is None
    else:
        assert (
            problem is not None and principal in problem and "admin" in problem
        )  # who, and the tier it needs


def test_the_start_refusal_and_the_editor_open_alike(roster: FakeRoster) -> None:
    principals = read_principals()
    problem = principal_problem(scripted_profile(principal="chat-view", sandboxed=False), principals)
    editor = open_needs_text("chat-view", principals, can_sandbox=True)
    assert problem is not None
    assert problem.startswith(OPEN_NEEDS)
    assert editor.startswith(OPEN_NEEDS)


def test_a_demotion_shows_at_the_next_read(roster: FakeRoster) -> None:
    profile = scripted_profile(principal="chat-edit", sandboxed=True)
    assert may_see(profile, "eve", read_principals())
    roster.agents["chat-edit"] = AccessTier.ADMIN  # the agent outranks eve now
    assert not may_see(profile, "eve", read_principals())
    roster.agents["chat-edit"] = AccessTier.EDIT
    roster.users["eve"] = AccessTier.VIEW  # eve demoted
    assert not may_see(profile, "eve", read_principals())


def test_an_unknown_principal_does_not_start_and_only_admins_see_it(roster: FakeRoster) -> None:
    profile = scripted_profile(principal="chat-missing")
    principals = read_principals()
    problem = principal_problem(profile, principals)
    assert problem is not None and "chat-missing" in problem
    assert agent_tier(profile, principals) is None
    assert may_see(profile, "ada", principals)
    assert not may_see(profile, "eve", principals)


def test_an_unreadable_roster_lets_no_agent_start(roster: FakeRoster) -> None:
    profile = scripted_profile(principal="chat-edit")
    assert principal_problem(profile, ()) is not None
    assert not may_see(profile, "eve", ())


@pytest.mark.parametrize(
    ("from_loopback", "local_only", "allowed"),
    [
        (True, True, True),
        (False, True, False),
        (False, False, True),
    ],
)
def test_a_local_only_agent_takes_writes_only_from_this_machine(
    from_loopback: bool, local_only: bool, allowed: bool
) -> None:
    context = SimpleNamespace(from_loopback=from_loopback)
    profile = scripted_profile(local_only=local_only)
    assert is_local_session(context) is from_loopback  # type: ignore[arg-type]
    assert may_write(profile, context) is allowed  # type: ignore[arg-type]
