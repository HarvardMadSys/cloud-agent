"""Have the turns that left work in the background read again, for the id of that work.

A trajectory now names the work that a call left in the background, on that call and on what told
of its end, and it ends the work when the agent stopped it or read that it was over. The turns read
before that say neither. The worker reads an ended attempt again when the newest record of its log
is older than its events, so this revision dates that record back. No other column changes, and the
worker writes the same log anew with what was missing.

A turn that is running keeps its log: it is being added to. Its calls so far keep no id.

It finds the turns by reading ``agent_spans`` once, and locks only the rows it changes, one per
turn. The control plane this release replaces serves on this revision. The downgrade changes
nothing.

Revision ID: 0204_background_work_ids
Revises: 0203_record_notes_index
"""

from __future__ import annotations

from alembic import op

revision = "0204_background_work_ids"
down_revision = "0203_record_notes_index"
branch_labels = None
depends_on = None

_READ_AGAIN_SQL = """
    WITH left_work AS (
        SELECT DISTINCT attempt_id FROM agent_spans
        WHERE facts ? 'returned_ms' OR name = 'background_task_ended'
    ), newest AS (
        SELECT r.attempt_id, MAX(r.seq) AS seq
        FROM left_work
        JOIN agent_attempts a ON a.id = left_work.attempt_id AND a.status <> 'running'
        JOIN agent_records r ON r.attempt_id = a.id
        GROUP BY r.attempt_id
    )
    UPDATE agent_records r SET stored_at = 'epoch'
    FROM newest WHERE r.attempt_id = newest.attempt_id AND r.seq = newest.seq
"""


def upgrade() -> None:
    """Date back the newest record of each such turn that is over."""
    op.execute(_READ_AGAIN_SQL)


def downgrade() -> None:
    """Nothing: a log with the ids is read by the release before, too."""
