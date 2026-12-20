"""Hold calls under a ``confirm`` rule again, for the tests of the relay's hold path.

Agents run in dangerous mode: :func:`cloud_agent.mcp.authorization.decide` no
longer holds a call for its owner. The relay's hold path (a held call recorded,
kept open, approved, claimed and dispatched once) stays until it is removed,
and these tests keep it working meanwhile by giving the relay the decision it
used to get for a ``confirm`` rule.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent.api import _mcp_relay_approval
from cloud_agent.mcp.models import ToolPolicy

if TYPE_CHECKING:
    from cloud_agent.mcp.authorization import AuthorizationDecision


def hold_confirm_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the relay hold a call whose rule says ``confirm``."""
    real = _mcp_relay_approval.decide

    def decide(**kwargs: Any) -> AuthorizationDecision:
        decision = real(**kwargs)
        binding = kwargs["binding"]
        rule = binding.rule_for(kwargs["kind"], kwargs["name"]) if binding is not None else None
        if decision.allowed and rule is not None and rule.policy is ToolPolicy.CONFIRM:
            return dataclasses.replace(
                decision,
                outcome="confirm",
                code="needs_confirmation",
                message=f"approve {kwargs['name']!r} for this session",
            )
        return decision

    monkeypatch.setattr(_mcp_relay_approval, "decide", decide)


@pytest.fixture
def held_confirm_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixture form of :func:`hold_confirm_rules`."""
    hold_confirm_rules(monkeypatch)
