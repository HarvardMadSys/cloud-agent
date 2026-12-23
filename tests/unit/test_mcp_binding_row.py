"""The one stored shape of a binding, for admission and selection changes alike (#803)."""

from __future__ import annotations

from cloud_agent.mcp.authorization import binding_row
from cloud_agent.mcp.models import ThreadBinding, ToolPolicy, ToolRule


def test_a_binding_is_stored_with_its_revisions_rules_and_fingerprints() -> None:
    binding = ThreadBinding(
        thread_id="t",
        connection_id="7",
        alias="docs",
        config_revision=2,
        authorization_epoch=3,
        capability_revision=4,
        enabled=False,
        selection_pending=True,
        rules={"search": ToolRule(name="search", policy=ToolPolicy.ALLOW, fingerprint="f")},
        resource_rules={"file:///a": ToolPolicy.CONFIRM},
        prompt_rules={"intro": ToolPolicy.DENY},
    )
    assert binding_row(binding) == {
        "connection_id": 7,
        "alias": "docs",
        "enabled": False,
        "selection_pending": True,
        "config_revision": 2,
        "authorization_epoch": 3,
        "capability_revision": 4,
        "policy_revision": 1,
        "rules": {"search": {"policy": "allow", "fingerprint": "f"}},
        "resource_rules": {"file:///a": "confirm"},
        "prompt_rules": {"intro": "deny"},
    }
