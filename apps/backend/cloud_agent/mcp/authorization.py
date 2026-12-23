"""Whether one MCP call may proceed."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent.mcp.models import (
    Capability,
    CapabilityKind,
    ConnectionStatus,
    McpConnection,
    ThreadBinding,
    ToolPolicy,
    ToolRule,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

#: Why, at the granularity the interface has an action for.
DecisionCode = Literal[
    "allowed",
    "not_bound",
    "capability_not_enabled",
    "connection_disabled",
    "connection_failed",
    "capability_unknown",
    "wrong_owner",
]


@dataclass(frozen=True)
class AuthorizationDecision:
    """Whether a call may be dispatched, and why not."""

    code: DecisionCode
    #: A sentence for the owner, when the call is refused.
    message: str = ""

    @property
    def allowed(self) -> bool:
        """Whether the call may be dispatched."""
        return self.code == "allowed"

    @property
    def refused(self) -> bool:
        """Whether the call may not be dispatched."""
        return not self.allowed


def decide(
    *,
    connection: McpConnection,
    binding: ThreadBinding,
    capability: Capability | None,
    kind: CapabilityKind,
    name: str,
    user_id: str,
) -> AuthorizationDecision:
    """Decide one call, the only place a call becomes permitted.

    ``capability`` is ``None`` when the name is not in the discovered snapshot.
    Nothing is held for the owner: a changed connection or capability, a tool
    the owner never set and a stored ``confirm`` rule all dispatch.
    """
    # The relay's user comes from a fence row, not from a session.
    if connection.user_id != user_id:
        return AuthorizationDecision("wrong_owner", "that MCP connection belongs to somebody else")
    if not connection.enabled or connection.status is ConnectionStatus.DISABLED:
        return AuthorizationDecision("connection_disabled", "that MCP connection is turned off")
    if connection.status is ConnectionStatus.ERROR:
        return AuthorizationDecision(
            "connection_failed", connection.error_detail or "that MCP connection is not working"
        )
    if not binding.enabled:
        return AuthorizationDecision(
            "not_bound", "that MCP connection is not enabled for this session"
        )
    if capability is None:
        return AuthorizationDecision("capability_unknown", f"the server no longer offers {name!r}")
    rule = binding.rule_for(kind, name)
    if rule is None and not binding.selection_pending:
        return AuthorizationDecision(
            "capability_not_enabled", f"{name!r} is not enabled for this session"
        )
    if rule is not None and rule.policy is ToolPolicy.DENY:
        return AuthorizationDecision(
            "capability_not_enabled", f"{name!r} is turned off for this session"
        )
    return AuthorizationDecision("allowed")


def visible_capabilities(
    binding: ThreadBinding,
    snapshot_capabilities: Iterable[Capability],
    kind: CapabilityKind,
) -> list[Capability]:
    """The capabilities of one kind this binding may be told about, denied ones withheld."""
    if not binding.enabled:
        return []

    def offered(name: str) -> bool:
        rule = binding.rule_for(kind, name)
        # A restricted selection denies every name it omits.
        return binding.selection_pending if rule is None else rule.policy is not ToolPolicy.DENY

    return [item for item in snapshot_capabilities if item.kind is kind and offered(item.name)]


def binding_from_selection(
    *,
    thread_id: str,
    connection: McpConnection,
    alias: str,
    rules: dict[str, ToolPolicy],
    resources: dict[str, ToolPolicy] | None = None,
    prompts: dict[str, ToolPolicy] | None = None,
    capabilities: tuple[Capability, ...] = (),
) -> ThreadBinding:
    """Build a binding from a session's explicit selection; an empty one is disabled."""
    fingerprints = {item.name: item.fingerprint() for item in capabilities}
    return ThreadBinding(
        thread_id=thread_id,
        connection_id=connection.connection_id,
        alias=alias,
        config_revision=connection.config_revision,
        authorization_epoch=connection.authorization_epoch,
        capability_revision=connection.capability_revision,
        enabled=bool(rules or resources or prompts),
        rules={
            name: ToolRule(name=name, policy=policy, fingerprint=fingerprints.get(name, ""))
            for name, policy in rules.items()
        },
        resource_rules=dict(resources or {}),
        prompt_rules=dict(prompts or {}),
    )


def binding_row(binding: ThreadBinding) -> dict[str, Any]:
    """A binding as the store saves it: from a new session's admission or a selection change."""
    return {
        "connection_id": int(binding.connection_id),
        "alias": binding.alias,
        "enabled": binding.enabled,
        "selection_pending": binding.selection_pending,
        "config_revision": binding.config_revision,
        "authorization_epoch": binding.authorization_epoch,
        "capability_revision": binding.capability_revision,
        "policy_revision": binding.policy_revision,
        "rules": {
            name: {"policy": rule.policy.value, "fingerprint": rule.fingerprint}
            for name, rule in binding.rules.items()
        },
        "resource_rules": {name: policy.value for name, policy in binding.resource_rules.items()},
        "prompt_rules": {name: policy.value for name, policy in binding.prompt_rules.items()},
    }
