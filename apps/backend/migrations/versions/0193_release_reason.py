"""Keep why an attempt went back to the queue on its own row.

``agent_attempts.release_reason`` is the reason that an ``aborted`` attempt was released with. A
claim counts a turn's earlier returns by it, and the queue's status names it. There is no CHECK of
its values: hosts send them, and the API checks their form.

It is empty for every row when this revision runs, and stays so for an attempt that an earlier
control plane releases. For those the reason is read from the attempt's ``attempt_aborted`` event,
which is still written. This revision does not copy the old reasons: that would read the whole of
``agent_job_events``, which has no index on its type, and would miss those that the control plane
being replaced still releases afterwards.

Adding a nullable column changes only the catalog. It takes the table's ``ACCESS EXCLUSIVE`` lock,
for which the revision waits at most ``lock_timeout`` (five seconds) and otherwise fails with
nothing changed. The control plane this release replaces neither writes nor reads it. The downgrade
drops it, and loses nothing that the events do not hold.

Revision ID: 0193_release_reason
Revises: 0192_trajectory_times
"""

from __future__ import annotations

from alembic import op

revision = "0193_release_reason"
down_revision = "0192_trajectory_times"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the reason, empty for every attempt."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_attempts ADD COLUMN IF NOT EXISTS release_reason TEXT")


def downgrade() -> None:
    """Drop the column."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_attempts DROP COLUMN IF EXISTS release_reason")
