"""Settle the compute operations that an unexpected error left ``unknown``.

The worker used to end every operation that met an unexpected error, such as a
lost database connection, as ``unknown``. That state holds back every other
operation of the same server, so one failed read stopped the server's reads and
renewals until an administrator retried it.

- The worker now repeats the kinds whose second run does nothing twice
  (``repeats_safely`` in ``cloud_agent.domain.compute``). The ones already
  stopped wait for the worker, which continues them from their saved step. A
  ``retire`` that continues deletes its server.
- A ``rotate`` ends as ``blocked``, as a node replacement that stops for
  attention does, so the server's reads and renewals go on and an administrator
  can retry or cancel it. It does not continue by itself: nothing has read the
  server since it stopped, and continuing could lease a node for a machine that
  is gone. If its Host had not begun to stop, the Host takes work again.
- An ``acquire`` keeps its state. Its provider may have created a resource that
  an administrator has to identify. One whose resource is known could continue,
  but may have stopped while it sent a create for the instance on its lease,
  which nothing recorded then; an administrator retries it.

The control plane this release replaces serves on this revision. An operation
it leaves ``unknown`` after this ran can be retried under **Activity**.

It changes a few rows, which no worker holds, and waits at most ``lock_timeout``
(five seconds) for each. Running it again changes nothing. The downgrade changes
nothing: the operations have run since.

Revision ID: 0171_interrupted_operations
Revises: 0170_drop_mcp_sessions
"""

from __future__ import annotations

from alembic import op

revision = "0171_interrupted_operations"
down_revision = "0170_drop_mcp_sessions"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Continue what repeats safely, and stop node replacements for attention."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        UPDATE agent_compute_operations
           SET state = 'waiting', next_attempt_at = NOW(), updated_at = NOW()
         WHERE state = 'unknown'
           AND kind IN ('inspect', 'import', 'extend', 'retire', 'discard', 'upgrade')
        """
    )
    op.execute(
        """
        WITH untouched AS (
            UPDATE agent_compute_operations
               SET result = result || '{"hold_set": false}'::jsonb
             WHERE state = 'unknown' AND kind = 'rotate'
               AND NOT result @> '{"source_stopping": true}'
               AND NOT result @> '{"source_stopped": true}'
               AND NOT result @> '{"rebound": true}'
            RETURNING id
        )
        DELETE FROM agent_host_admission_holds h USING untouched
         WHERE h.purpose = 'rotation' AND h.source_id = untouched.id
        """
    )
    op.execute(
        """
        UPDATE agent_compute_operations SET state = 'blocked', updated_at = NOW()
         WHERE state = 'unknown' AND kind = 'rotate'
        """
    )


def downgrade() -> None:
    """Change nothing: the operations have run since."""
