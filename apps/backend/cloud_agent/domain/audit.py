"""The admin audit trail's vocabulary: who acted, on what, and with what result.

Every action the trail records is declared once, in :data:`ACTIONS`: the filter
it belongs to, whether it changed something or read someone's data, what it
acted on, and whether its result arrives later. A writer passes only what it
knows — the action, its actor, the affected user and the details — and
:func:`attribute` answers the rest, so a new action is one entry here rather
than a convention every writer has to repeat. The Audit log's filters, its
sentences and its outcome all read the same entry.

Who acted is not declared here. ``actor_id`` has one shape for every writer
(``admin:<account id>``, ``self:<account id>``, ``token:<token id>``,
``admin-token``, a worker's name), and the database derives the kind from it in
the generated column ``actor_type``, so every row is classified by one rule,
whichever control plane wrote it.

Operators read the trail as "Reading a task's recorded events" in
``docs/developer/operations.md`` describes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

#: Who can act. ``admin`` is an administrator's session, ``named_token`` a
#: named admin token, which an administrator owns, ``user`` an account acting
#: on itself and ``anonymous`` a request with no account (sign-up, a password
#: reset); ``break_glass`` is access that belongs to no account — the shared
#: ``ADMIN_TOKEN``, first-run setup, the bootstrap command; ``service`` a named
#: automation; ``system`` the control plane acting on its own policy.
ActorType = Literal["admin", "named_token", "break_glass", "service", "system", "user", "anonymous"]

#: The actors the Audit log shows unless asked for everything: people, and the
#: admin tokens they own. A use of break-glass access is always worth a look,
#: so it is never hidden.
PEOPLE: tuple[ActorType, ...] = ("admin", "named_token", "break_glass")

#: The prefix of a named admin token's actor: ``token:<token id>``.
NAMED_TOKEN_ACTOR = "token:"

AuditCategory = Literal[
    "accounts",
    "settings",
    "servers",
    "sandboxes",
    "measurements",
    "sensitive_access",
    "access_control",
    "admin_access",
]

#: ``change`` altered the platform or someone else's account or data;
#: ``access`` opened someone's data to the actor; ``self_service`` is an
#: account changing itself.
AuditKind = Literal["change", "access", "self_service"]

#: What the request did. ``requested`` was accepted and runs later; its final
#: result is :data:`FinalOutcome`. ``refused`` and ``replayed`` changed nothing.
Outcome = Literal["applied", "requested", "refused", "failed", "replayed"]
FinalOutcome = Literal["applied", "failed", "cancelled"]

#: The target id of an action that acts on every account at once.
ALL = "all"


@dataclass(frozen=True, slots=True)
class AuditAction:
    """One recorded action and how its row is read.

    Attributes:
        name: The dotted action name stored in the row.
        category: The Audit log filter that shows it.
        target_type: What it acts on (``account``, ``host``, ``sandbox`` ...).
        target_key: The ``details`` key holding the target's id. ``None`` for
            an account action, whose target is the affected user, or for one
            with a :attr:`fixed_target`.
        fixed_target: The target id of an action that always acts on the same
            thing, such as the application settings.
        kind: ``change``, ``access`` or ``self_service``.
        correlation_key: The ``details`` key naming the operation or request
            whose result arrives later, when there is one.
        asynchronous: Recorded when accepted rather than when done: its
            outcome is ``requested`` and the result is reported separately.
    """

    name: str
    category: AuditCategory
    target_type: str
    target_key: str | None = None
    fixed_target: str | None = None
    kind: AuditKind = "change"
    correlation_key: str | None = None
    asynchronous: bool = False


def _account(name: str, *, kind: AuditKind = "change") -> AuditAction:
    return AuditAction(f"agent.local_account.{name}", "accounts", "account", kind=kind)


def _host(name: str, key: str = "host", *, category: AuditCategory = "servers") -> AuditAction:
    return AuditAction(f"agent.runner_host.{name}", category, "host", key)


def _compute(name: str, target_type: str, key: str, *, correlated: bool = False) -> AuditAction:
    return AuditAction(
        f"agent.compute.{name}",
        "servers",
        target_type,
        key,
        correlation_key="operation_id" if correlated else None,
        asynchronous=correlated,
    )


def _setting(name: str, target: str) -> AuditAction:
    return AuditAction(name, "settings", "setting", fixed_target=target)


def _provided(name: str) -> AuditAction:
    return AuditAction(
        f"agent.operator_model_connection.{name}", "settings", "model_source", "connection_id"
    )


def _sandbox(name: str, *, correlated: bool = False) -> AuditAction:
    return AuditAction(
        f"agent.sandbox.{name}",
        "sandboxes",
        "sandbox",
        "sandbox_id",
        correlation_key="request_id" if correlated else None,
        asynchronous=correlated,
    )


_DECLARED: tuple[AuditAction, ...] = (
    # Administrators deciding about an account (domain.accounts.AdminAction).
    *(
        _account(name)
        for name in (
            "approve",
            "reject",
            "revoke",
            "suspend",
            "restore",
            "grant_admin",
            "revoke_admin",
            "delete",
            "resume",
            "annotate",
            "set_running_turns",
            "erase",
            "transfer_team",
            "setup_admin",
            "import",
        )
    ),
    # An account changing itself.
    *(
        _account(name, kind="self_service")
        for name in (
            "signup",
            "password_set",
            "password_change",
            "request_bind_email",
            "bind_phone",
            "remove_phone",
            "link_provider",
            "unlink_provider",
            "reclaim",
            "self_delete",
        )
    ),
    AuditAction("agent.local_login_events.purge", "accounts", "account", fixed_target=ALL),
    AuditAction("agent.local_broadcast.create", "accounts", "broadcast", "broadcast_id"),
    AuditAction("agent.local_broadcast.cancel", "accounts", "broadcast", "broadcast_id"),
    AuditAction("agent.local_signup_domain.add", "access_control", "signup_domain", "domain"),
    AuditAction("agent.local_signup_domain.remove", "access_control", "signup_domain", "domain"),
    # Settings, the deployment's and one server's.
    _setting("agent.settings.update", "application"),
    _setting("agent.host_settings.set", "host_defaults"),
    _setting("agent.sandbox_archive_settings.set", "sandbox_archive"),
    _setting("agent.compute.cloudlab_defaults.set", "cloudlab_defaults"),
    _setting("agent.compute.chameleon_defaults.set", "chameleon_defaults"),
    _setting("agent.compute.cloudlab_autoscaling.set", "cloudlab_autoscaling"),
    _setting("agent.compute.ssh_key.set", "compute_ssh_key"),
    _setting("agent.database.pgadmin.setup", "pgadmin"),
    _setting("agent.source_control.github_app_created", "github_app"),
    AuditAction("agent.runtime_version.set", "settings", "runtime", "runtime"),
    AuditAction("agent.runtime_version.upgrade", "settings", "runtime", "runtime"),
    _host("set_settings", category="settings"),
    # Models the deployment provides.
    *(
        _provided(name)
        for name in (
            "create",
            "update",
            "rotate_key",
            "enable",
            "disable",
            "delete",
        )
    ),
    # Servers in the pool.
    # Placement: no host named means "any available server".
    AuditAction("agent.runner_host.set_active", "servers", "host", "new_host", fixed_target="any"),
    _host("drain"),
    _host("undrain"),
    _host("remove"),
    _host("forget"),
    _host("set_slots"),
    _host("enroll_token_issued"),
    _compute("profile.create", "compute_profile", "profile_id"),
    _compute("profile.automatic_create", "compute_profile", "profile_id"),
    _compute("profile.remove", "compute_profile", "profile_id"),
    _compute("connection.create", "compute_connection", "connection_id"),
    _compute("connection.update", "compute_connection", "connection_id"),
    _compute("connection.remove", "compute_connection", "connection_id"),
    _compute("server.add", "compute_operation", "operation_id", correlated=True),
    _compute("server.preflight", "compute_operation", "operation_id", correlated=True),
    _compute("server.remove", "compute_server", "allocation_id"),
    _compute("server.force_remove", "compute_server", "allocation_id"),
    _compute("allocation.import", "compute_operation", "operation_id", correlated=True),
    _compute("allocation.policy", "compute_server", "allocation_id"),
    _compute("allocation.extend", "compute_server", "allocation_id", correlated=True),
    _compute("allocation.rotate", "compute_server", "allocation_id", correlated=True),
    _compute("allocation.retire", "compute_server", "allocation_id", correlated=True),
    _compute("operation.retry", "compute_operation", "operation_id", correlated=True),
    _compute("operation.cancel", "compute_operation", "operation_id", correlated=True),
    _compute("operation.resolve", "compute_operation", "operation_id", correlated=True),
    _compute("operation.confirm_absent", "compute_operation", "operation_id", correlated=True),
    # Sandboxes, across owners.
    _sandbox("archive"),
    _sandbox("restore"),
    _sandbox("stop"),
    _sandbox("delete.requested", correlated=True),
    _sandbox("delete.retry_resumed", correlated=True),
    # Admin access: named admin tokens, and uses of the shared ADMIN_TOKEN,
    # one row per source address per hour (domain.admin_tokens).
    AuditAction("agent.admin_token.create", "admin_access", "admin_token", "token_id"),
    AuditAction("agent.admin_token.revoke", "admin_access", "admin_token", "token_id"),
    AuditAction(
        "agent.admin_token.shared_use",
        "admin_access",
        "admin_token",
        fixed_target="shared",
        kind="access",
    ),
    # Measurements.
    AuditAction("agent.profiling.start", "measurements", "measurement", fixed_target="operations"),
    AuditAction("agent.profiling.stop", "measurements", "measurement", fixed_target="operations"),
    # Someone else's data, opened to the actor.
    AuditAction(
        "agent.database.pgadmin.open",
        "sensitive_access",
        "database",
        fixed_target="pgadmin",
        kind="access",
    ),
    AuditAction(
        "agent.database.query",
        "sensitive_access",
        "database",
        "table",
        fixed_target="query",
        kind="access",
    ),
    AuditAction(
        "agent.database.backup.download",
        "sensitive_access",
        "database",
        fixed_target="backup",
        kind="access",
    ),
)

#: Every action the trail records, by name.
ACTIONS: dict[str, AuditAction] = {action.name: action for action in _DECLARED}

if len(ACTIONS) != len(_DECLARED):  # pragma: no cover - a declaration typo
    raise RuntimeError("an audit action is declared twice")

#: The actions the admin Overview lists as recent sensitive events. They take
#: access away or give it back, delete, change a role, change who may sign up
#: or how the deployment runs, remove a server, or change a server's lease
#: policy. Routine work stays on the Audit log only: approving or rejecting an
#: application (the Overview counts pending ones), notes, broadcasts, sandbox
#: and measurement controls, and reads of stored data (its "Data access"
#: filter).
SENSITIVE_ACTIONS: tuple[str, ...] = (
    # Suspensions and withdrawn access, and their reversal.
    "agent.local_account.suspend",
    "agent.local_account.restore",
    "agent.local_account.revoke",
    "agent.local_account.resume",
    # Deletions.
    "agent.local_account.delete",
    "agent.local_account.erase",
    "agent.local_login_events.purge",
    # Roles.
    "agent.local_account.grant_admin",
    "agent.local_account.revoke_admin",
    "agent.local_account.setup_admin",
    "agent.local_account.transfer_team",
    # Who may sign up.
    "agent.local_signup_domain.add",
    "agent.local_signup_domain.remove",
    # Settings: every action the Audit log files under Settings.
    "agent.settings.update",
    "agent.host_settings.set",
    "agent.runner_host.set_settings",
    "agent.sandbox_archive_settings.set",
    "agent.compute.cloudlab_defaults.set",
    "agent.compute.chameleon_defaults.set",
    "agent.compute.cloudlab_autoscaling.set",
    "agent.compute.ssh_key.set",
    "agent.database.pgadmin.setup",
    "agent.source_control.github_app_created",
    "agent.runtime_version.set",
    "agent.runtime_version.upgrade",
    "agent.operator_model_connection.create",
    "agent.operator_model_connection.update",
    "agent.operator_model_connection.rotate_key",
    "agent.operator_model_connection.enable",
    "agent.operator_model_connection.disable",
    "agent.operator_model_connection.delete",
    # Servers removed, and the lease policy.
    "agent.runner_host.remove",
    "agent.runner_host.forget",
    "agent.compute.server.remove",
    "agent.compute.server.force_remove",
    "agent.compute.allocation.retire",
    "agent.compute.allocation.policy",
)


def audit_action(name: str) -> AuditAction | None:
    """The declaration of ``name``, or ``None`` for an action nobody declared."""
    return ACTIONS.get(name)


def actions_in(category: AuditCategory) -> tuple[str, ...]:
    """Every action the ``category`` filter shows."""
    return tuple(action.name for action in _DECLARED if action.category == category)


def actor_account_id(actor_id: str | None) -> str | None:
    """The account behind an ``admin:`` or ``self:`` actor; ``None`` for any other."""
    for prefix in ("admin:", "self:"):
        if actor_id and actor_id.startswith(prefix):
            return actor_id[len(prefix) :] or None
    return None


def actor_token_id(actor_id: str | None) -> str | None:
    """The named admin token behind a ``token:`` actor; ``None`` for any other."""
    if actor_id and actor_id.startswith(NAMED_TOKEN_ACTOR):
        return actor_id[len(NAMED_TOKEN_ACTOR) :] or None
    return None


@dataclass(frozen=True, slots=True)
class Attribution:
    """What a row acted on and what came of it, as stored beside its details."""

    target_type: str
    target_id: str
    correlation_id: str | None
    outcome: Outcome


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value)
    return text or None


def outcome_of(action: AuditAction | None, *, success: bool, details: Mapping[str, Any]) -> Outcome:
    """The outcome a row records.

    A measurement Start or Stop names its own (``refused``, ``replayed``);
    otherwise a failure is ``failed``, an action whose work runs later is
    ``requested``, and anything else ``applied``.
    """
    recorded = details.get("outcome")
    if recorded in ("refused", "replayed"):
        return recorded
    if not success:
        return "failed"
    if action is not None and action.asynchronous:
        return "requested"
    return "applied"


def attribute(
    name: str,
    *,
    details: Mapping[str, Any] | None,
    subject_user_id: str | None,
    success: bool,
) -> Attribution:
    """What the row for ``name`` acted on, its correlation and its outcome.

    An action nobody declared still gets a row: its target reads as
    ``unknown``, because losing the record would be worse than misfiling it.
    """
    details = details or {}
    action = audit_action(name)
    if action is None:
        return Attribution(
            "unknown",
            subject_user_id or "unknown",
            None,
            outcome_of(None, success=success, details=details),
        )
    target_id = _text(details.get(action.target_key)) if action.target_key else None
    if target_id is None and action.target_type == "account":
        target_id = subject_user_id
    target_id = target_id or action.fixed_target or "unknown"
    correlation = _text(details.get(action.correlation_key)) if action.correlation_key else None
    return Attribution(
        action.target_type,
        target_id,
        correlation,
        outcome_of(action, success=success, details=details),
    )


__all__ = [
    "ACTIONS",
    "ALL",
    "NAMED_TOKEN_ACTOR",
    "PEOPLE",
    "SENSITIVE_ACTIONS",
    "ActorType",
    "Attribution",
    "AuditAction",
    "AuditCategory",
    "AuditKind",
    "FinalOutcome",
    "Outcome",
    "actions_in",
    "actor_account_id",
    "actor_token_id",
    "attribute",
    "audit_action",
    "outcome_of",
]
