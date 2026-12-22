"""Index the running turns by owner.

While running turns per user are capped (``turns.max_running_per_user``), every
claim counts the turns that run: once for all owners as it selects a turn, and
once for the turn's owner while it holds the lock that lets one claim at a time
start a turn of that owner. ``idx_agent_jobs_notification_active`` leads to an
owner's queued turns too, so for an owner with 5,000 queued turns among 100,000
that second count read 5,000 rows, in about 5 ms. ``idx_agent_jobs_running``
holds only the running turns, no more than the hosts have slots, and answers it
from the index alone, in about 0.01 ms.

No row changes. A turn enters the index when a claim starts it, and leaves it
when it ends.

The control plane this release replaces keeps writing turns, so the index is
built ``CONCURRENTLY``, in an autocommit block. The build reads ``agent_jobs``
twice and waits for the transactions already running to finish. One that is
interrupted leaves an invalid index, which running the migration again drops
and builds again. That control plane serves on this revision: the index adds
nothing it has to know about.

The downgrade drops the index, and refuses nothing.

Revision ID: 0164_running_turns_index
Revises: 0163_admin_tokens
"""

from __future__ import annotations

from alembic import op

revision = "0164_running_turns_index"
down_revision = "0163_admin_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Build the index without holding off writes of turns."""
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_jobs_running")
        op.execute(
            "CREATE INDEX CONCURRENTLY idx_agent_jobs_running ON agent_jobs (user_id) "
            "WHERE state = 'running'"
        )


def downgrade() -> None:
    """Drop the index, without holding off writes of turns."""
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_jobs_running")
