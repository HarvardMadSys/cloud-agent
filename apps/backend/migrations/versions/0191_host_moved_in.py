"""Record which replacements their Host moved to before this release.

A server that a move left with a copy of a Host's files holds back the erasure of
that Host's accounts. The replacement of a finished move is told apart by
``host_moved_in`` in the result of its acquisition, which the control plane now writes
when the Host moves in. This revision writes it for the past, for a replacement

- on whose server a Host of the pool runs, whatever its name, or
- that is the one its move gave the Host to, as the move's own record says, unless the
  Host is back on the old server.

That record is deleted with the old server's. A finished move without it, whose Host was
removed from the pool as well, cannot be told from a replacement that is kept, and stays
unmarked; the upgrade notes say how to look and how to set the mark.

It changes one row for each finished move, and waits at most ``lock_timeout`` (five
seconds) for each, or fails with nothing changed. Running it again changes nothing. The
control plane this release replaces serves on this revision and ignores the mark. The
downgrade removes it.

Revision ID: 0191_host_moved_in
Revises: 0190_termination_reported
"""

from __future__ import annotations

from alembic import op

revision = "0191_host_moved_in"
down_revision = "0190_termination_reported"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Mark the replacements that have their Host, or had it when their move ended."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        UPDATE agent_compute_operations acquired
           SET result = acquired.result || '{"host_moved_in": true}'::jsonb
         WHERE acquired.kind = 'acquire'
           AND acquired.parameters->>'rotation_operation_id' IS NOT NULL
           AND acquired.result->>'host_moved_in' IS NULL
           AND (EXISTS (
                   SELECT 1 FROM agent_runner_hosts h
                   JOIN agent_compute_nodes n ON n.id = h.compute_node_id
                   WHERE n.allocation_id = acquired.allocation_id
               ) OR EXISTS (
                   SELECT 1 FROM agent_compute_operations moved
                   WHERE moved.id = acquired.parameters->>'rotation_operation_id'
                     AND moved.kind = 'rotate'
                     AND moved.result->>'rebound' = 'true'
                     AND moved.result->'candidate'->>'id' = acquired.allocation_id
                     AND NOT EXISTS (
                         SELECT 1 FROM agent_runner_hosts h
                         JOIN agent_compute_nodes n ON n.id = h.compute_node_id
                         WHERE n.allocation_id = moved.allocation_id
                           AND h.host = moved.result->'slot'->>'host'
                     )
               ))
        """
    )


def downgrade() -> None:
    """Remove the mark."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "UPDATE agent_compute_operations SET result = result - 'host_moved_in' "
        "WHERE kind = 'acquire' AND result ? 'host_moved_in'"
    )
