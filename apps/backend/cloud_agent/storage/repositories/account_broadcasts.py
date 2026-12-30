"""Administrator mail to accounts: the snapshot, the claim and each recipient's outcome.

Recipients are fixed in the transaction that creates the broadcast. One process at a time
sends it: a claim older than :data:`STALE_CLAIM` can be taken over, and resumes with the
recipients still pending. The sender holds the claim's token before every message and
records each outcome only while the token is still the broadcast's, so at most the one
message in flight when a claim changes hands is mailed twice.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.metrics import BackgroundQueue
from cloud_agent.storage._sql.local_accounts import write_audit
from cloud_agent.storage._sql.queue_figures import queue_figures_sql

if TYPE_CHECKING:
    from datetime import datetime

    import asyncpg

#: A claim this old belongs to a process that stopped; another may resume it.
STALE_CLAIM = "15 minutes"

_AUDIENCE_SQL = """
FROM agent_local_accounts a
JOIN agent_local_admissions m ON m.account_id = a.id
JOIN agent_local_login_identities e ON e.account_id = a.id AND e.kind = 'email'
    AND e.verified_at IS NOT NULL
WHERE a.status = ANY($1::text[]) AND a.status <> 'deleted' AND m.status = ANY($2::text[])
  AND a.erased_at IS NULL
"""

_HOLD_SQL = """
UPDATE agent_local_broadcasts SET claimed_at = NOW()
WHERE id = $1 AND claim_token = $2 AND status = 'sending'
RETURNING 1
"""

_TIME_TO_SEND_SQL = "(status = 'scheduled' AND (scheduled_at IS NULL OR scheduled_at <= NOW()))"
_SENDER_GONE_SQL = f"(status = 'sending' AND claimed_at < NOW() - INTERVAL '{STALE_CLAIM}')"

#: Another process always takes over a claim, so only an announcement that was over and reached
#: nobody was given up.
BROADCAST_FIGURES_SQL = queue_figures_sql(
    BackgroundQueue.ANNOUNCEMENTS,
    f"""
    SELECT CASE WHEN {_TIME_TO_SEND_SQL} THEN COALESCE(scheduled_at, created_at)
                WHEN {_SENDER_GONE_SQL} THEN claimed_at + INTERVAL '{STALE_CLAIM}'
           END AS due_since,
           FALSE AS given_up
    FROM agent_local_broadcasts
    WHERE status IN ('scheduled', 'sending') AND (status = 'scheduled' OR {_SENDER_GONE_SQL})
    UNION ALL
    SELECT NULL, TRUE FROM agent_local_broadcasts WHERE status = 'failed'
    """,
)

#: Of the broadcast ``b``, with what became of its recipients so far.
_ROW = """
b.id, b.subject, b.status, b.recipient_count, b.scheduled_at, b.sent_at, b.created_by,
b.created_at, b.template_key, b.target_statuses, b.target_admissions,
coalesce(b.sent_count, o.sent_count) AS sent_count,
coalesce(b.failed_count, o.failed_count) AS failed_count,
coalesce(b.skipped_count, o.skipped_count) AS skipped_count,
CASE WHEN b.status IN ('scheduled', 'cancelled') THEN 0
     ELSE b.recipient_count
          - coalesce(b.sent_count + b.failed_count + b.skipped_count, o.stored) END AS erased_count
"""

_COUNTS = """
count(*) FILTER (WHERE r.status = 'sent') AS sent_count,
count(*) FILTER (WHERE r.status = 'failed') AS failed_count,
count(*) FILTER (WHERE r.status = 'skipped') AS skipped_count
"""

#: Counted only while it goes out: a finished one stores its counts, and of one that has not begun
#: they are zero. The previous release finishes one without storing them.
_OUTCOMES_SQL = f"""
CROSS JOIN LATERAL (
    SELECT {_COUNTS}, count(*) AS stored
    FROM agent_local_broadcast_recipients r
    WHERE r.broadcast_id = b.id AND b.sent_count IS NULL
      AND b.status NOT IN ('scheduled', 'cancelled')
) o
"""


class BroadcastsMixin:
    """Administrator mail; mixed into the local-account repository."""

    _pool: asyncpg.Pool

    async def broadcast_audience(self, *, statuses: list[str], admissions: list[str]) -> int:
        """How many accounts a broadcast to these states would reach now."""
        async with self._pool.acquire() as conn:
            return int(
                await conn.fetchval(f"SELECT count(*) {_AUDIENCE_SQL}", statuses, admissions)
            )

    async def broadcast_audience_counts(self) -> list[dict[str, Any]]:
        """How many it would reach for each ``status`` and ``admission`` that has any."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT a.status, m.status AS admission, count(*) AS count {_AUDIENCE_SQL}
                GROUP BY a.status, m.status ORDER BY a.status, m.status
                """,
                ["active", "suspended"],
                ["not_applied", "pending", "approved", "rejected", "revoked"],
            )
        return [dict(row) for row in rows]

    async def create_broadcast(
        self,
        *,
        broadcast_id: str,
        subject: str,
        body_html: str,
        body_text: str,
        template_key: str | None,
        statuses: list[str],
        admissions: list[str],
        scheduled_at: datetime | None,
        created_by: str,
        admin_ip: str,
        request_key: str | None = None,
    ) -> int | None:
        """Create a scheduled broadcast with its recipients fixed now; how many.

        ``None``, with nothing created, when a broadcast has this ``request_key``.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            # With the same key in an open transaction this waits for that one to end.
            created = await conn.fetchval(
                """
                INSERT INTO agent_local_broadcasts
                    (id, subject, body_html, body_text, template_key, target_statuses,
                     target_admissions, scheduled_at, created_by, request_key)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                ON CONFLICT (request_key) DO NOTHING
                RETURNING id
                """,
                broadcast_id,
                subject,
                body_html,
                body_text,
                template_key,
                statuses,
                admissions,
                scheduled_at,
                created_by,
                request_key,
            )
            if created is None:
                return None
            status = await conn.execute(
                f"""
                INSERT INTO agent_local_broadcast_recipients (broadcast_id, account_id, email)
                SELECT $3, a.id, e.value {_AUDIENCE_SQL}
                """,
                statuses,
                admissions,
                broadcast_id,
            )
            count = int(status.split()[-1])
            await conn.execute(
                "UPDATE agent_local_broadcasts SET recipient_count = $2 WHERE id = $1",
                broadcast_id,
                count,
            )
            await write_audit(
                conn,
                action="agent.local_broadcast.create",
                actor_id=created_by,
                admin_ip=admin_ip,
                account_id=None,
                details={"broadcast_id": broadcast_id, "recipients": count},
            )
            return count

    async def broadcast_of_request(self, request_key: str) -> tuple[dict[str, Any], str] | None:
        """The broadcast created with this key and its plain text; ``None`` if there is none."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {_ROW}, b.body_text FROM agent_local_broadcasts b {_OUTCOMES_SQL} "
                "WHERE b.request_key = $1",
                request_key,
            )
        if row is None:
            return None
        found = dict(row)
        return found, str(found.pop("body_text"))

    async def list_broadcasts(self, *, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        """Broadcasts, newest first, and how many there are."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {_ROW} FROM agent_local_broadcasts b {_OUTCOMES_SQL} "
                "ORDER BY b.created_at DESC, b.id DESC LIMIT $1 OFFSET $2",
                limit,
                offset,
            )
            total = await conn.fetchval("SELECT count(*) FROM agent_local_broadcasts")
        return [dict(row) for row in rows], int(total)

    async def broadcast_detail(
        self, *, broadcast_id: str, limit: int, offset: int
    ) -> tuple[dict[str, Any], list[dict[str, Any]], int] | None:
        """One broadcast with its body, a page of its recipients and their total.

        Those it failed for come first. ``None`` if the broadcast is unknown.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {_ROW}, b.body_html, b.body_text "
                f"FROM agent_local_broadcasts b {_OUTCOMES_SQL} WHERE b.id = $1",
                broadcast_id,
            )
            if row is None:
                return None
            recipients = await conn.fetch(
                "SELECT account_id, email, status, error, sent_at "
                "FROM agent_local_broadcast_recipients WHERE broadcast_id = $1 "
                "ORDER BY status = 'failed' DESC, account_id LIMIT $2 OFFSET $3",
                broadcast_id,
                limit,
                offset,
            )
            total = await conn.fetchval(
                "SELECT count(*) FROM agent_local_broadcast_recipients WHERE broadcast_id = $1",
                broadcast_id,
            )
        return dict(row), [dict(r) for r in recipients], int(total)

    async def cancel_broadcast(
        self, *, broadcast_id: str, actor_id: str, admin_ip: str
    ) -> str | None:
        """Cancel a scheduled broadcast; its status after, or ``None`` if unknown.

        Only a broadcast still waiting to be sent can be cancelled; the status
        returned says what it is otherwise.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            status = await conn.fetchval(
                "SELECT status FROM agent_local_broadcasts WHERE id = $1 FOR UPDATE", broadcast_id
            )
            if status != "scheduled":
                return status
            await conn.execute(
                "UPDATE agent_local_broadcasts SET status = 'cancelled' WHERE id = $1", broadcast_id
            )
            await write_audit(
                conn,
                action="agent.local_broadcast.cancel",
                actor_id=actor_id,
                admin_ip=admin_ip,
                account_id=None,
                details={"broadcast_id": broadcast_id},
            )
            return "cancelled"

    async def claim_due_broadcast(self) -> dict[str, Any] | None:
        """Claim one broadcast that is due, or whose sender stopped; ``None`` if none."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                UPDATE agent_local_broadcasts
                SET status = 'sending', claimed_at = NOW(), claim_token = gen_random_uuid()::text
                WHERE id = (
                    SELECT id FROM agent_local_broadcasts
                    WHERE {_TIME_TO_SEND_SQL}
                       OR {_SENDER_GONE_SQL}
                    ORDER BY coalesce(scheduled_at, created_at), id
                    FOR UPDATE SKIP LOCKED LIMIT 1
                )
                RETURNING id, subject, body_html, body_text, claim_token
                """
            )
        return dict(row) if row is not None else None

    async def pending_broadcast_recipients(
        self, *, broadcast_id: str, limit: int
    ) -> list[dict[str, Any]]:
        """The next recipients still pending, with whether each may still be mailed."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT r.account_id, r.email,
                       (a.status <> 'deleted' AND a.erased_at IS NULL
                        AND e.value = r.email AND e.verified_at IS NOT NULL) AS deliverable
                FROM agent_local_broadcast_recipients r
                JOIN agent_local_accounts a ON a.id = r.account_id
                LEFT JOIN agent_local_login_identities e
                    ON e.account_id = r.account_id AND e.kind = 'email'
                WHERE r.broadcast_id = $1 AND r.status = 'pending'
                ORDER BY r.account_id LIMIT $2
                """,
                broadcast_id,
                limit,
            )
        return [dict(row) for row in rows]

    async def hold_broadcast_claim(self, *, broadcast_id: str, claim_token: str) -> bool:
        """Refresh the claim if it is still this sender's; ``False`` once another took it."""
        async with self._pool.acquire() as conn:
            return bool(await conn.fetchval(_HOLD_SQL, broadcast_id, claim_token))

    async def record_broadcast_results(
        self,
        *,
        broadcast_id: str,
        claim_token: str,
        outcomes: list[tuple[str, str, str | None]],
    ) -> bool:
        """Record each handled recipient's ``(account_id, status, error)`` while the claim is this sender's.

        The claim is refreshed as it records; ``False`` (nothing recorded) once
        another sender took it over.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            if not await conn.fetchval(_HOLD_SQL, broadcast_id, claim_token):
                return False
            await conn.execute(
                """
                UPDATE agent_local_broadcast_recipients AS r
                SET status = u.status, error = u.error,
                    sent_at = CASE WHEN u.status = 'sent' THEN NOW() END
                FROM unnest($2::text[], $3::text[], $4::text[]) AS u(account_id, status, error)
                WHERE r.broadcast_id = $1 AND r.account_id = u.account_id AND r.status = 'pending'
                """,
                broadcast_id,
                [outcome[0] for outcome in outcomes],
                [outcome[1] for outcome in outcomes],
                [outcome[2] for outcome in outcomes],
            )
            return True

    async def finish_broadcast(self, *, broadcast_id: str, claim_token: str) -> str | None:
        """Close a fully handled broadcast; its final status, or ``None`` if the claim was lost.

        The status is ``failed`` if nothing was sent and something failed. When
        the claim is no longer this sender's, its new holder closes it.
        """
        async with self._pool.acquire() as conn:
            status = await conn.fetchval(
                f"""
                UPDATE agent_local_broadcasts b
                SET sent_at = NOW(),
                    status = CASE WHEN o.sent_count = 0 AND o.failed_count > 0
                                  THEN 'failed' ELSE 'sent' END,
                    sent_count = o.sent_count, failed_count = o.failed_count,
                    skipped_count = o.skipped_count
                FROM (SELECT {_COUNTS} FROM agent_local_broadcast_recipients r
                      WHERE r.broadcast_id = $1) o
                WHERE b.id = $1 AND b.status = 'sending' AND b.claim_token = $2
                RETURNING b.status
                """,
                broadcast_id,
                claim_token,
            )
        return None if status is None else str(status)
