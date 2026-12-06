"""Who may see an agent, who may write to it, and whether it may start.

Read live on every call, from core's roster read (``agent_principals()``), so a
demoted user or agent principal takes effect at the next redraw:

- An agent counts as its principal's tier. An open one, which keeps its own tools
  (every agent that is not sandboxed), needs a principal with ``admin``
  (:data:`OPEN_TIER`), since a shell holds the authority of the machine: with a lower
  one it does not start, and it counts as ``admin``.
- A user sees an agent when their tier is at least the agent's.
- Everyone who sees it may write to it, unless the profile is ``local_only`` and the
  session is not on the studio's machine.
- An agent whose principal is not in the roster does not start; only admins see it,
  marked with the problem.

With authentication off there is no roster: every agent is visible and may start.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from haybale_agents.chat.profiles import AgentProfile
from haywire.api.workbench import AccessTier, AgentPrincipal, agent_principals, resolve_tier

if TYPE_CHECKING:
    from haywire.api.workbench import SessionContext

Principals = Sequence[AgentPrincipal] | None
"""What ``agent_principals()`` answered: ``None`` with authentication off."""

OPEN_TIER = AccessTier.ADMIN
"""The tier an open agent's principal needs: its own tools hold the authority of the machine."""


def read_principals() -> Principals:
    """Return the agent principals that can reach this studio now (``None``: authentication off)."""
    return agent_principals()


OPEN_NEEDS = f"An open agent needs a principal with {OPEN_TIER.value} access."
"""The rule an open agent breaks with a lower principal, as the Agents editor says it."""


def open_allowed(*, sandboxed: bool, tier: AccessTier | None) -> bool:
    """Return whether an agent may be open with a principal of ``tier``: sandboxed, or ``OPEN_TIER``.

    ``tier`` ``None``: the principal is not in the roster.
    """
    return sandboxed or (tier is not None and tier.satisfies(OPEN_TIER))


def open_needs_text(principal: object, principals: Principals, *, can_sandbox: bool) -> str:
    """Return why an open agent cannot be added with ``principal``, and what to do (the Agents editor).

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


def principal_problem(profile: AgentProfile, principals: Principals) -> str | None:
    """Return why ``profile``'s agent may not start, or ``None`` when it may."""
    if principals is None:
        return None
    tier = principal_tier(profile.principal, principals)
    if tier is None:
        return f"The principal {profile.principal!r} is not in the roster; create it in Accounts."
    if not open_allowed(sandboxed=profile.sandboxed, tier=tier):
        return (
            f"An open agent needs a principal with {OPEN_TIER.value}; {profile.principal} has "
            f"{tier.value}. Choose another in Edit, or make the agent Sandboxed."
        )
    return None


def principal_tier(name: str, principals: Principals) -> AccessTier | None:
    """Return the tier of the principal ``name``, or ``None`` when it is not in the roster.

    With authentication off every principal holds ``admin``.
    """
    if principals is None:
        return AccessTier.ADMIN
    return next((p.tier for p in principals if p.name == name), None)


def agent_tier(profile: AgentProfile, principals: Principals) -> AccessTier | None:
    """Return the tier ``profile``'s agent counts as, or ``None`` when its principal is unknown.

    With authentication off every principal holds ``admin``.
    """
    tier = principal_tier(profile.principal, principals)
    if tier is None:
        return None
    if not open_allowed(sandboxed=profile.sandboxed, tier=tier):
        return OPEN_TIER
    return tier


def may_see(profile: AgentProfile, principal: str | None, principals: Principals) -> bool:
    """Return whether the session of ``principal`` sees ``profile``'s agent."""
    user = resolve_tier(principal)
    tier = agent_tier(profile, principals)
    if tier is None:
        return user.satisfies(AccessTier.ADMIN)
    return user.satisfies(tier)


def may_write(profile: AgentProfile, context: SessionContext) -> bool:
    """Return whether ``context``'s session may prompt the agent and answer its cards.

    Seeing the agent is checked separately (:func:`may_see`).
    """
    return not profile.local_only or is_local_session(context)


def is_local_session(context: SessionContext) -> bool:
    """Return whether ``context``'s browser runs on the studio's machine.

    Core decides it from the visitor's real address, after trusted proxies; an address
    it cannot read counts as remote.
    """
    return context.from_loopback is True


def tier_text(profile: AgentProfile, tier: AccessTier, principals: Principals) -> str:
    """Return the tier tag's tooltip: who sees the agent, and what it may do in the studio.

    The tag shows the tier the agent counts as (:func:`agent_tier`), which decides who
    sees it. In the studio the bridge still caps it at its principal's own tier.
    """
    if principals is None:
        return "Authentication is off: everyone sees this agent, and in the studio it acts as admin."
    own = principal_tier(profile.principal, principals)
    acts = f"In the studio it acts as its principal {profile.principal}"
    acts += f", with {own.value}." if own is not None else "."
    if own is not None and own != tier:
        return f"{acts} It is open (its own tools are on), so it counts as {tier.value}: only users with {tier.value} see it."
    return f"{acts} Users with {tier.value} or more see it."
