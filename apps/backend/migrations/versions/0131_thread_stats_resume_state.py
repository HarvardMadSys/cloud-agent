"""Store each thread-stats rollup's reduction state beside it.

Revision ID: 0131_thread_stats_resume_state
Revises: 0130_drop_event_notify_trigger

``agent_attempt_thread_stats`` (0099) caches each attempt's rollup against the
attempt's newest event sequence, and a read that found newer events reduced
the attempt again from its first event. The owner's usage push, sent on every
model call, reduced all of the job's events each time. Reducer version 3
stores the reduction's state beside the rollup (``state``), with the sequence
it reached, so a read reduces only the events after it, and the usage push is
served from the same rollups.

The column is nullable and has no default, so adding it rewrites no row and
holds the table's lock only for the catalog change. Rows written before it have
no state and name reducer version 2: each such attempt is reduced once more
from its first event the next time it is read. A control plane from before this
revision neither selects nor writes the column, so it keeps serving; while both
serve, each treats the rows the other wrote as stale and reduces them again,
and every answer stays exact. The cache stays derived and rebuildable, and the
downgrade drops the column.
"""

from __future__ import annotations

from alembic import op

revision = "0131_thread_stats_resume_state"
down_revision = "0130_drop_event_notify_trigger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the nullable state column; existing rows are reduced again when read."""
    op.execute("ALTER TABLE agent_attempt_thread_stats ADD COLUMN state JSONB")


def downgrade() -> None:
    """Drop the column; an earlier reducer rebuilds the rows this one wrote."""
    op.execute("ALTER TABLE agent_attempt_thread_stats DROP COLUMN state")
