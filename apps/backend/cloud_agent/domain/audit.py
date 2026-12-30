"""The admin audit trail's vocabulary: who acted, on what, and with what result.

Every action is declared once, in :data:`ACTIONS`; a writer passes what it knows and
:func:`attribute` answers the rest. ``actor_id`` has one shape for every writer (``admin:<account
id>``, ``self:<account id>``, ``token:<token id>``, ``admin-token``, a worker's name), from which
the database generates ``actor_type``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

#: Who can act. ``break_glass`` is access that belongs to no account: the shared ``ADMIN_TOKEN``,
#: first-run setup, the bootstrap command.
ActorType = Literal["admin", "named_token", "break_glass", "service", "system", "user", "anonymous"]

#: The actors the Audit log shows unless asked for everything.
PEOPLE: tuple[ActorType, ...] = ("admin", "named_token", "break_glass")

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

#: ``access`` opened someone's data to the actor; ``self_service`` is an account changing itself.
AuditKind = Literal["change", "access", "self_service"]

#: ``requested`` runs later and ends in a :data:`FinalOutcome`; ``refused`` and ``replayed`` changed
#: nothing.
Outcome = Literal["applied", "requested", "refused", "failed", "replayed"]
FinalOutcome = Literal["applied", "failed", "cancelled"]

#: The target id of an action that acts on every account at once.
ALL = "all"


@dataclass(frozen=True, slots=True)
class AuditAction:
    """One recorded action and how its row is read.

    ``target_key`` and ``correlation_key`` are the ``details`` keys holding the target's id and the
    later operation's; ``fixed_target`` is the target of an action that always acts on the same
    thing. An ``asynchronous`` action is recorded when accepted, its outcome ``requested``.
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


def _host(name: str, *, category: AuditCategory = "servers") -> AuditAction:
    return AuditAction(f"agent.runner_host.{name}", category, "host", "host")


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
    # Administrators deciding about an account.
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
    _setting("agent.settings.update", "application"),
    _setting("agent.settings.test_alert", "alert_webhook_url"),
    _setting("agent.host_settings.set", "host_defaults"),
    _setting("agent.sandbox_archive_settings.set", "sandbox_archive"),
    _setting("agent.compute.cloudlab_defaults.set", "cloudlab_defaults"),
    _setting("agent.compute.chameleon_defaults.set", "chameleon_defaults"),
    _setting("agent.compute.cloudlab_autoscaling.set", "cloudlab_autoscaling"),
    _setting("agent.compute.defaults.set", "compute_defaults"),
    _setting("agent.compute.ssh_key.set", "compute_ssh_key"),
    _setting("agent.compute.server_setup.set", "server_setup"),
    _setting("agent.database.pgadmin.setup", "pgadmin"),
    _setting("agent.source_control.github_app_created", "github_app"),
    AuditAction("agent.runtime_version.set", "settings", "runtime", "runtime"),
    AuditAction("agent.runtime_version.upgrade", "settings", "runtime", "runtime"),
    _host("set_settings", category="settings"),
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
    # No host named means "any available server".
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
    # The pool has no record of its own to name.
    AuditAction(
        "agent.compute.autoscaling.retry", "servers", "setting", fixed_target="cloudlab_autoscaling"
    ),
    _compute("operation.retry", "compute_operation", "operation_id", correlated=True),
    _compute("operation.cancel", "compute_operation", "operation_id", correlated=True),
    _compute("operation.resolve", "compute_operation", "operation_id", correlated=True),
    _compute("operation.confirm_absent", "compute_operation", "operation_id", correlated=True),
    _sandbox("archive"),
    _sandbox("restore"),
    _sandbox("restore_checkpoint"),
    _sandbox("stop"),
    _sandbox("delete.requested", correlated=True),
    _sandbox("delete.retry_resumed", correlated=True),
    # ``shared_use`` is one row per client per hour (domain.admin_tokens).
    AuditAction("agent.admin_token.create", "admin_access", "admin_token", "token_id"),
    AuditAction("agent.admin_token.revoke", "admin_access", "admin_token", "token_id"),
    AuditAction(
        "agent.admin_token.shared_use",
        "admin_access",
        "admin_token",
        fixed_target="shared",
        kind="access",
    ),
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

#: The changes that the Overview lists: those of who may do what, of the settings, and of what is
#: rented and what it costs. Every other change is in :data:`ROUTINE_ACTIONS`.
SENSITIVE_ACTIONS: tuple[str, ...] = (
    "agent.local_account.approve",
    "agent.local_account.reject",
    "agent.local_account.import",
    "agent.local_account.suspend",
    "agent.local_account.restore",
    "agent.local_account.revoke",
    "agent.local_account.resume",
    "agent.local_account.delete",
    "agent.local_account.erase",
    "agent.local_account.set_running_turns",
    "agent.local_account.grant_admin",
    "agent.local_account.revoke_admin",
    "agent.local_account.setup_admin",
    "agent.local_account.transfer_team",
    "agent.local_login_events.purge",
    "agent.local_signup_domain.add",
    "agent.local_signup_domain.remove",
    "agent.admin_token.create",
    "agent.admin_token.revoke",
    # Settings: every action the Audit log files under Settings, and two it files under Servers.
    "agent.settings.update",
    "agent.settings.test_alert",
    "agent.host_settings.set",
    "agent.runner_host.set_settings",
    # A save of only the server for new sandboxes, or of only a server's turns at once.
    "agent.runner_host.set_active",
    "agent.runner_host.set_slots",
    "agent.sandbox_archive_settings.set",
    "agent.compute.cloudlab_defaults.set",
    "agent.compute.chameleon_defaults.set",
    "agent.compute.cloudlab_autoscaling.set",
    "agent.compute.defaults.set",
    "agent.compute.ssh_key.set",
    "agent.compute.server_setup.set",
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
    # Servers: the accounts and keys they are reached with, and each that comes, stays or goes.
    "agent.compute.connection.create",
    "agent.compute.connection.update",
    "agent.compute.connection.remove",
    "agent.compute.server.add",
    "agent.compute.server.remove",
    "agent.compute.server.force_remove",
    # The pool adds servers again after it stopped.
    "agent.compute.autoscaling.retry",
    "agent.compute.allocation.import",
    "agent.compute.allocation.policy",
    "agent.compute.allocation.extend",
    "agent.compute.allocation.rotate",
    "agent.compute.allocation.retire",
    "agent.runner_host.enroll_token_issued",
    "agent.runner_host.remove",
    "agent.runner_host.forget",
)

#: The changes that only the Audit log lists: daily work, and steps of a change listed above.
ROUTINE_ACTIONS: tuple[str, ...] = (
    "agent.local_account.annotate",
    "agent.local_broadcast.create",
    "agent.local_broadcast.cancel",
    "agent.runner_host.drain",
    "agent.runner_host.undrain",
    "agent.compute.profile.create",
    "agent.compute.profile.automatic_create",
    "agent.compute.profile.remove",
    "agent.compute.server.preflight",
    "agent.compute.operation.retry",
    "agent.compute.operation.cancel",
    "agent.compute.operation.resolve",
    "agent.compute.operation.confirm_absent",
    "agent.sandbox.archive",
    "agent.sandbox.restore",
    "agent.sandbox.restore_checkpoint",
    "agent.sandbox.stop",
    "agent.sandbox.delete.requested",
    "agent.sandbox.delete.retry_resumed",
    "agent.profiling.start",
    "agent.profiling.stop",
)


def audit_action(name: str) -> AuditAction | None:
    """The declaration of ``name``, or ``None`` for an action nobody declared."""
    return ACTIONS.get(name)


def actions_in(
    category: AuditCategory | None = None, kind: AuditKind | None = None
) -> tuple[str, ...]:
    """Every action the ``category`` and ``kind`` filters show together."""
    return tuple(
        action.name
        for action in _DECLARED
        if category in (None, action.category) and kind in (None, action.kind)
    )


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
    """The outcome a row records; a measurement Start or Stop names its own."""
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

    An action nobody declared still gets a row, its target ``unknown``.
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
