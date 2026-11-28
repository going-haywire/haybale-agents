"""Who sees an agent, who may write to it, and whether it may start (design round 2, 2.3)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from chat_support import FakeRoster, scripted_profile
from haybale_agents.chat.access import (
    agent_tier,
    is_local_session,
    may_see,
    may_write,
    principal_problem,
    read_principals,
)
from haybale_agents.chat.profiles import LOCKED, OPEN, SANDBOXED
from haywire.api.workbench import AccessTier

pytestmark = [pytest.mark.unit]


def test_with_authentication_off_every_agent_is_visible_and_may_start() -> None:
    profile = scripted_profile(principal="anyone")
    assert read_principals() is None
    assert principal_problem(profile, None) is None
    assert agent_tier(profile, None) is AccessTier.ADMIN
    assert may_see(profile, None, None)


@pytest.mark.parametrize(
    ("principal", "own_tools", "tier"),
    [
        ("chat-view", LOCKED, AccessTier.VIEW),
        ("chat-view", SANDBOXED, AccessTier.VIEW),
        ("chat-view", OPEN, AccessTier.EDIT),
        ("chat-edit", OPEN, AccessTier.EDIT),
        ("chat-admin", LOCKED, AccessTier.ADMIN),
        ("chat-admin", OPEN, AccessTier.ADMIN),
    ],
)
def test_an_agent_counts_as_its_principal_and_as_at_least_edit_with_open_tools(
    roster: FakeRoster, principal: str, own_tools: str, tier: AccessTier
) -> None:
    profile = scripted_profile(principal=principal, own_tools=own_tools)
    assert agent_tier(profile, read_principals()) is tier


@pytest.mark.parametrize(
    ("user", "sees_view_agent", "sees_open_agent", "sees_admin_agent"),
    [
        ("vic", True, False, False),
        ("otto", True, False, False),
        ("eve", True, True, False),
        ("ada", True, True, True),
    ],
)
def test_a_user_sees_the_agents_whose_tier_theirs_reaches(
    roster: FakeRoster, user: str, sees_view_agent: bool, sees_open_agent: bool, sees_admin_agent: bool
) -> None:
    principals = read_principals()
    view_agent = scripted_profile(principal="chat-view", own_tools=LOCKED)
    open_agent = scripted_profile(principal="chat-view", own_tools=OPEN)
    admin_agent = scripted_profile(principal="chat-admin", own_tools=LOCKED)
    assert may_see(view_agent, user, principals) is sees_view_agent
    assert may_see(open_agent, user, principals) is sees_open_agent
    assert may_see(admin_agent, user, principals) is sees_admin_agent


def test_a_demotion_shows_at_the_next_read(roster: FakeRoster) -> None:
    profile = scripted_profile(principal="chat-edit", own_tools=LOCKED)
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
    assert problem is not None and "'chat-missing' is not in the roster" in problem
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
        (None, True, False),  # a context without the flag counts as remote
        (False, False, True),
    ],
)
def test_a_local_only_agent_takes_writes_only_from_this_machine(
    from_loopback: bool | None, local_only: bool, allowed: bool
) -> None:
    context = SimpleNamespace() if from_loopback is None else SimpleNamespace(from_loopback=from_loopback)
    profile = scripted_profile(local_only=local_only)
    assert is_local_session(context) is bool(from_loopback)
    assert may_write(profile, context) is allowed
