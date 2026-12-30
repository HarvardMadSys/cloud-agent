"""The one place a row reaches the admin audit trail (:func:`insert_audit_row`).

It fills what a writer does not know from the action's declaration
(:mod:`cloud_agent.domain.audit`): the target, the correlation and the outcome,
and the names of the actor and the affected user as they are now.

**Recording an action never makes the action fail.** The row is written in a
savepoint of the caller's transaction: the change and its record commit
together, and when the insert fails only the savepoint rolls back, the change
commits without it, and the failure is logged and counted in
``agent_admin_audit_write_failures`` for the Audit log to show.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.audit import actor_account_id, actor_token_id, attribute, audit_action
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from cloud_agent.domain.audit import FinalOutcome

logger = get_logger(__name__)

#: An account's name as the Audit log shows it: the login name, else the email,
#: the phone number or the profile name. Read when the row is written and kept,
#: so the row still names the account after it changes its name or is erased.
NAMES_SQL = """
SELECT a.id, COALESCE(n.value, e.value, p.value, a.user_name) AS label
FROM agent_local_accounts a
LEFT JOIN agent_local_login_identities n ON n.account_id = a.id AND n.kind = 'login_name'
LEFT JOIN agent_local_login_identities e ON e.account_id = a.id AND e.kind = 'email'
LEFT JOIN agent_local_login_identities p ON p.account_id = a.id AND p.kind = 'phone'
WHERE a.id = ANY($1::text[])
"""

INSERT_SQL = """
INSERT INTO agent_admin_audit_log
    (action, actor_id, admin_ip, target_user_id, details, success,
     actor_label, target_type, target_id, target_label, subject_label,
     outcome, reason, correlation_id)
VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7, $8, $9, $10, $11, $12, $13, $14)
RETURNING id
"""

_FAILURE_SQL = """
INSERT INTO agent_admin_audit_write_failures (action, actor_id, error) VALUES ($1, $2, $3)
"""

#: The request a ``requested`` row reported against, newest first: a sandbox
#: deletion resumed after its retries ran out keeps its request id.
_REQUEST_SQL = """
SELECT id FROM agent_admin_audit_log
WHERE correlation_id = $1 AND action = ANY($2::text[])
ORDER BY id DESC LIMIT 1
"""

#: A row ``l`` whose result is that of the compute operation it names.
COMPUTE_REQUEST_SQL = "l.outcome = 'requested' AND starts_with(l.action, 'agent.compute.')"

#: What the operation ``o`` came to, as a row's final result; null until it ends.
OPERATION_RESULT_SQL = """CASE o.state
           WHEN 'succeeded' THEN 'applied'
           WHEN 'failed' THEN 'failed'
           WHEN 'cancelled' THEN 'cancelled'
       END"""

#: A row ``l`` as it is read back: with its result, and with what became of its accounts since.
AUDIT_ROW_SQL = f"""
SELECT l.id, l.action, l.actor_id, l.actor_type, l.actor_label, l.admin_ip,
       l.target_user_id, l.subject_label, l.target_type, l.target_id, l.target_label,
       l.details, l.success, l.outcome, l.reason, l.correlation_id, l.created_at,
       COALESCE(r.outcome, {OPERATION_RESULT_SQL},
           CASE WHEN {COMPUTE_REQUEST_SQL} AND o.id IS NULL THEN 'unrecorded' END) AS result,
       COALESCE(r.created_at, CASE WHEN o.state IN ('succeeded', 'failed', 'cancelled')
           THEN o.completed_at END) AS result_at,
       CASE WHEN r.outcome IS NULL AND o.state NOT IN ('succeeded', 'failed', 'cancelled')
           THEN o.updated_at END AS progress_at,
       COALESCE(actor.status = 'deleted', FALSE) AS actor_deleted,
       COALESCE(actor.erased_at IS NOT NULL, FALSE) AS actor_erased,
       COALESCE(subject.status = 'deleted', FALSE) AS subject_deleted,
       COALESCE(subject.erased_at IS NOT NULL, FALSE) AS subject_erased,
       tok.name AS actor_token_name, tok.owner_account_id AS actor_token_owner_id
FROM agent_admin_audit_log l
LEFT JOIN agent_admin_audit_outcomes r ON r.event_id = l.id
LEFT JOIN agent_compute_operations o
       ON {COMPUTE_REQUEST_SQL} AND o.id = l.correlation_id
LEFT JOIN agent_admin_tokens tok
       ON starts_with(l.actor_id, 'token:') AND tok.id = substr(l.actor_id, 7)
LEFT JOIN agent_local_accounts actor ON actor.id = CASE
       WHEN starts_with(l.actor_id, 'admin:') THEN substr(l.actor_id, 7)
       WHEN starts_with(l.actor_id, 'self:') THEN substr(l.actor_id, 6)
       WHEN starts_with(l.actor_id, 'token:') THEN tok.owner_account_id
     END
LEFT JOIN agent_local_accounts subject ON subject.id = l.target_user_id
"""


async def newest_audit_rows[T](
    conn: Any,
    conditions: Sequence[str],
    args: Sequence[Any],
    read: Callable[[Any], T | None],
    *,
    before_id: int | None,
    limit: int,
) -> list[T]:
    """The rows ``l`` that meet every condition, newest first, each as ``read`` returns it.

    Up to ``limit``, below ``before_id``. A row for which ``read`` returns ``None`` does not count:
    older ones are read in its place.
    """
    statement = f"{AUDIT_ROW_SQL} WHERE {' AND '.join(conditions) or 'TRUE'}"
    found: list[T] = []
    while len(found) < limit:
        older, page = "", [*args, limit]
        if before_id is not None:
            page.append(before_id)
            older = f"AND l.id < ${len(page)}"
        rows = await conn.fetch(
            f"{statement} {older} ORDER BY l.id DESC LIMIT ${len(args) + 1}", *page
        )
        found += [one for row in rows if (one := read(row)) is not None]
        if len(rows) < limit:
            break
        before_id = rows[-1]["id"]
    return found[:limit]


_KEEP_OPERATION_RESULTS_SQL = f"""
INSERT INTO agent_admin_audit_outcomes (event_id, outcome, reported_by, details, created_at)
SELECT l.id,
       COALESCE({OPERATION_RESULT_SQL},
           CASE WHEN o.kind = 'retire' AND $2 THEN 'applied' ELSE 'cancelled' END),
       'compute-server-removal',
       jsonb_build_object('operation_state', o.state), COALESCE(o.completed_at, NOW())
FROM agent_compute_operations o
JOIN agent_admin_audit_log l ON {COMPUTE_REQUEST_SQL} AND l.correlation_id = o.id
WHERE o.allocation_id = $1
ON CONFLICT (event_id) DO NOTHING
"""


#: The name the trail last recorded for an account, for one that no longer has
#: any: the erasure's own row is written after its identities are gone.
_REMEMBERED_SQL = """
SELECT ids.id, (
    SELECT l.subject_label FROM agent_admin_audit_log l
    WHERE l.target_user_id = ids.id AND l.subject_label IS NOT NULL
    ORDER BY l.id DESC LIMIT 1
) AS label
FROM unnest($1::text[]) AS ids(id)
"""


_TOKEN_OWNER_SQL = "SELECT owner_account_id FROM agent_admin_tokens WHERE id = $1"


async def _acting_account(conn: Any, actor_id: str) -> str | None:
    """The account an actor names: its own, or the owner of a named admin token."""
    token = actor_token_id(actor_id)
    if token is None:
        return actor_account_id(actor_id)
    return await conn.fetchval(_TOKEN_OWNER_SQL, token)


async def _names(conn: Any, *account_ids: str | None) -> dict[str, str]:
    wanted = sorted({account_id for account_id in account_ids if account_id})
    if not wanted:
        return {}
    rows = await conn.fetch(NAMES_SQL, wanted)
    names = {row["id"]: row["label"] for row in rows if row["label"]}
    missing = [account_id for account_id in wanted if account_id not in names]
    if missing:
        rows = await conn.fetch(_REMEMBERED_SQL, missing)
        names.update({row["id"]: row["label"] for row in rows if row["label"]})
    return names


async def _insert(
    conn: Any,
    *,
    action: str,
    actor_id: str,
    admin_ip: str,
    target_user_id: str | None,
    details: Mapping[str, Any] | None,
    success: bool,
    reason: str | None,
) -> int:
    attribution = attribute(
        action, details=details, subject_user_id=target_user_id, success=success
    )
    actor_account = await _acting_account(conn, actor_id)
    names = await _names(conn, actor_account, target_user_id)
    subject_label = names.get(target_user_id) if target_user_id else None
    target_label = (
        subject_label
        if attribution.target_type == "account" and attribution.target_id == target_user_id
        else None
    )
    return await conn.fetchval(
        INSERT_SQL,
        action,
        actor_id,
        admin_ip,
        target_user_id,
        json.dumps(dict(details)) if details is not None else None,
        success,
        names.get(actor_account) if actor_account else None,
        attribution.target_type,
        attribution.target_id,
        target_label,
        subject_label,
        attribution.outcome,
        (reason or None) and reason[:2000],
        attribution.correlation_id,
    )


async def _count_failure(conn: Any, action: str, actor_id: str, error: BaseException) -> None:
    try:
        async with conn.transaction():
            await conn.execute(
                _FAILURE_SQL, action[:200], actor_id[:200], type(error).__name__[:200]
            )
    except Exception:
        logger.debug("agent_admin_audit_failure_uncounted", exc_info=True)


async def insert_audit_row(
    conn: Any,
    *,
    action: str,
    actor_id: str,
    admin_ip: str,
    target_user_id: str | None = None,
    details: Mapping[str, Any] | None = None,
    success: bool = True,
    reason: str | None = None,
) -> int | None:
    """Append one row to the admin audit trail; its id, or ``None`` if it could not be written.

    Never raises. Call it inside the transaction of the change it records.
    ``details`` never holds a credential. ``action`` is declared in
    :data:`cloud_agent.domain.audit.ACTIONS`.
    """
    if audit_action(action) is None:
        logger.error(
            "agent_admin_audit_undeclared_action",
            extra={"event": "agent_admin_audit_undeclared_action", "action": action},
        )
    try:
        async with conn.transaction():
            return await _insert(
                conn,
                action=action,
                actor_id=actor_id,
                admin_ip=admin_ip,
                target_user_id=target_user_id,
                details=details,
                success=success,
                reason=reason,
            )
    except Exception as exc:
        logger.error(
            "agent_admin_audit_write_failed",
            exc_info=True,
            extra={
                "event": "agent_admin_audit_write_failed",
                "action": action,
                "actor_id": actor_id,
                "target_user_id": target_user_id,
            },
        )
        await _count_failure(conn, action, actor_id, exc)
        return None


async def report_final_outcome(
    conn: Any,
    *,
    requested_actions: tuple[str, ...],
    correlation_id: str,
    outcome: FinalOutcome,
    reported_by: str,
    details: Mapping[str, Any] | None = None,
) -> None:
    """Set the final result of the newest matching ``requested`` row; never raise.

    A request recorded by no row is left alone.
    """
    try:
        async with conn.transaction():
            event_id = await conn.fetchval(_REQUEST_SQL, correlation_id, list(requested_actions))
            if event_id is None:
                return
            await conn.execute(
                """
                INSERT INTO agent_admin_audit_outcomes (event_id, outcome, reported_by, details)
                VALUES ($1, $2, $3, $4::jsonb)
                ON CONFLICT (event_id) DO UPDATE
                SET outcome = EXCLUDED.outcome, reported_by = EXCLUDED.reported_by,
                    details = EXCLUDED.details, created_at = NOW()
                """,
                event_id,
                outcome,
                reported_by,
                json.dumps(dict(details or {})),
            )
    except Exception:
        logger.error(
            "agent_admin_audit_outcome_write_failed",
            exc_info=True,
            extra={
                "event": "agent_admin_audit_outcome_write_failed",
                "correlation_id": correlation_id,
            },
        )


async def keep_operation_results(conn: Any, *, allocation_id: str, gone: bool) -> None:
    """Keep the results of a removed server's operations before they are deleted; never raise.

    Call it in the deleting transaction. An operation that had not ended is ended by the
    deletion, so its requests read as cancelled. A release of a server already ``gone``
    reads as applied, as its own next run would have settled it.
    """
    try:
        async with conn.transaction():
            await conn.execute(_KEEP_OPERATION_RESULTS_SQL, allocation_id, gone)
    except Exception:
        logger.error(
            "agent_admin_audit_outcome_write_failed",
            exc_info=True,
            extra={
                "event": "agent_admin_audit_outcome_write_failed",
                "allocation_id": allocation_id,
            },
        )
