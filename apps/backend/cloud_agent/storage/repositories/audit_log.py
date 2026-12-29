"""The admin audit trail, read back for the Audit log page and the Overview.

A ``requested`` row's final result comes from ``agent_admin_audit_outcomes`` (sandbox
deletions, and the operations of a removed server) or from the compute operation the row
names, whose own state is the result. With neither, a server request's result was lost.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.storage._sql.admin_audit import COMPUTE_REQUEST_SQL, OPERATION_RESULT_SQL
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime
    from typing import Any

    import asyncpg

_SELECT = f"""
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

#: Where each text filter looks. The page shows an account by the name it has now, which is
#: not always the recorded one. A named admin token is also found by its name.
_ACTOR_TEXT = "concat_ws(' ', l.actor_id, l.actor_label, actor.user_name, tok.name)"
_TARGET_TEXT = (
    "concat_ws(' ', l.target_type, l.target_id, l.target_label, l.target_user_id,"
    " l.subject_label, subject.user_name)"
)
_ANY_TEXT = (
    "concat_ws(' ', l.action, l.actor_id, l.actor_label, actor.user_name, tok.name, l.admin_ip,"
    " l.target_type, l.target_id, l.target_label, l.target_user_id, l.subject_label,"
    " subject.user_name, l.reason, l.details::text)"
)


def _contains(text: str) -> str:
    """Match ``text`` anywhere, with LIKE's own wildcards taken literally."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class PostgresAuditLogRepository:
    """The admin audit trail, read back newest first for the Audit log page."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def list_admin_actions(
        self,
        *,
        actions: Sequence[str] = (),
        actor_types: Sequence[str] = (),
        subject_user_id: str | None = None,
        target: tuple[str, str] | None = None,
        action: str | None = None,
        actor: str | None = None,
        target_text: str | None = None,
        text: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        before_id: int | None = None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Return up to ``limit`` audit rows, newest first.

        Newest first by ``id``, which only grows, so ``before_id`` pages
        through rows written while the page was open without repeating or
        skipping one. Every filter is a condition on the row itself, so the
        same filters with the next ``before_id`` continue the same list.

        The text filters match case-insensitively anywhere in the columns they
        name, joined by spaces, with ``%`` and ``_`` taken literally.

        Args:
            actions: Keep only these exact actions. Empty keeps every action.
            actor_types: Keep only rows whose actor is of these kinds. Empty
                keeps every actor.
            subject_user_id: Keep only rows about this user: the account
                itself, or something it owns.
            target: Keep only rows that acted on this ``(type, id)``.
            action: Keep only this exact action.
            actor: Keep only rows whose actor id or name contains this.
            target_text: Keep only rows whose target type, id or name, or the
                affected user's id or name, contains this.
            text: Keep only rows that contain this in any of the above, the
                action, the caller's address, the reason or the details.
            since: Keep only rows recorded at or after this instant.
            until: Keep only rows recorded before this instant.
            before_id: Keep only rows older than this one, for the next page.
            limit: The most rows to return.

        Returns:
            Rows with ``id``, ``action``, ``actor_id``, ``actor_type``,
            ``actor_label``, ``admin_ip``, ``target_user_id``,
            ``subject_label``, ``target_type``, ``target_id``,
            ``target_label``, ``details`` (decoded, or ``None``), ``success``,
            ``outcome``, ``reason``, ``correlation_id``, ``created_at``, the
            final result of a ``requested`` row as ``result`` and
            ``result_at`` (``None`` while it is still running), and
            ``progress_at``: when a server operation still running last
            changed (``None`` for any other row). A server request whose
            operation is gone and left no result has the ``result``
            ``unrecorded``, with no ``result_at``.
        """
        conditions: list[str] = []
        args: list[Any] = []

        def bind(value: Any) -> str:
            args.append(value)
            return f"${len(args)}"

        if actions:
            conditions.append(f"l.action = ANY({bind(list(actions))}::text[])")
        if actor_types:
            conditions.append(f"l.actor_type = ANY({bind(list(actor_types))}::text[])")
        if subject_user_id is not None:
            # An account action's target is its affected user.
            conditions.append(f"l.target_user_id = {bind(subject_user_id)}")
        if target is not None:
            conditions.append(
                f"l.target_type = {bind(target[0])} AND l.target_id = {bind(target[1])}"
            )
        if action is not None:
            conditions.append(f"l.action = {bind(action)}")
        for column, value in ((_ACTOR_TEXT, actor), (_TARGET_TEXT, target_text), (_ANY_TEXT, text)):
            if value:
                conditions.append(f"{column} ILIKE {bind(_contains(value))} ESCAPE '\\'")
        for comparison, moment in ((">=", since), ("<", until)):
            if moment is not None:
                conditions.append(f"l.created_at {comparison} {bind(moment)}")
        if before_id is not None:
            conditions.append(f"l.id < {bind(before_id)}")
        # Every value travels as a bound parameter.
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_SELECT} {where} ORDER BY l.id DESC LIMIT {bind(limit)}", *args
            )
        return [{**dict(row), "details": load_json(row["details"])} for row in rows]

    async def first_actions(
        self, *, action: str, target_type: str, target_ids: Sequence[str]
    ) -> dict[str, dict[str, Any]]:
        """Return the oldest row of ``action`` on each of these targets.

        Answers "who added this" for a record that does not keep it itself:
        the compute pages name who added each account and SSH key from its
        ``agent.compute.connection.create`` row.

        Args:
            action: The exact action, such as ``agent.compute.connection.create``.
            target_type: What the action acts on, such as ``compute_connection``.
            target_ids: The targets to look up. Empty reads nothing.

        Returns:
            One row per target that has one, by target id, with the columns
            :meth:`list_admin_actions` returns. A target without a row (its
            write failed) is absent.
        """
        if not target_ids:
            return {}
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"{_SELECT} WHERE l.action = $1 AND l.target_type = $2"
                " AND l.target_id = ANY($3::text[]) ORDER BY l.id",
                action,
                target_type,
                list(target_ids),
            )
        first: dict[str, dict[str, Any]] = {}
        for row in rows:
            first.setdefault(row["target_id"], {**dict(row), "details": load_json(row["details"])})
        return first

    async def write_failures_since(self, since: datetime) -> tuple[int, datetime | None]:
        """How many audit writes failed since ``since``, and when the latest did."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT count(*) AS failures, max(created_at) AS latest "
                "FROM agent_admin_audit_write_failures WHERE created_at >= $1",
                since,
            )
        return int(row["failures"]), row["latest"]
