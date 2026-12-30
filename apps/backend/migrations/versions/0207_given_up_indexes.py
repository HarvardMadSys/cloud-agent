"""Index the work that the background queues gave up, for its count in the metrics.

Every read of the metrics counts the rows of five queues that are not tried again unless a person
asks: server operations, sandbox deletions, goals, announcements and environment runs. The
finished rows of these tables are kept, and no index told the two kinds apart, so each count read
the whole table, the conversations for the goals. Each index holds only the given-up rows. An open
operation also has to know the ``unknown`` ones, which hold their server.

A row is written to one of these indexes only when its work is given up or taken up again. The
columns they name are in other indexes of their tables already, or change together with one that
is, so an update that could reuse its row's place (HOT) still can.

No row changes. The control plane this release replaces keeps writing, so every index is built
``CONCURRENTLY``, in an autocommit block. A build reads its table twice and waits for the
transactions already running to finish. One that is interrupted leaves an invalid index; running
the migration again drops it and builds it again.

That control plane serves on this revision if its claim of a server operation reads only the
operations of one server for each due one (#3124). With an earlier claim, PostgreSQL may use
``idx_compute_operations_stopped`` to read every open operation for each due one: at 20,000 due
operations and statistics from before that backlog, one claim took over 20 s. So deploy a version
with that claim first. Before going back to an earlier one, downgrade this revision too.

The downgrade drops the five, and refuses nothing.

Revision ID: 0207_given_up_indexes
Revises: 0206_configuration_history_index
"""

from __future__ import annotations

from alembic import op

revision = "0207_given_up_indexes"
down_revision = "0206_configuration_history_index"
branch_labels = None
depends_on = None

#: Name -> what it indexes.
INDEXES = {
    "idx_compute_operations_stopped": (
        "agent_compute_operations (state) WHERE state IN ('blocked', 'failed', 'unknown')"
    ),
    "idx_agent_sandboxes_deletion_failed": "agent_sandboxes (id) WHERE deletion_state = 'failed'",
    "idx_agent_threads_goal_not_scheduled": (
        "agent_threads (id) WHERE goal_pause_reason = 'scheduling_failed'"
    ),
    "idx_agent_local_broadcasts_failed": "agent_local_broadcasts (id) WHERE status = 'failed'",
    # The tenth claim is a run's last.
    "idx_agent_environment_runs_not_started": (
        "agent_environment_runs (id) WHERE state = 'failed' AND lease_generation >= 10"
    ),
}


def upgrade() -> None:
    """Build the indexes, holding off no write."""
    with op.get_context().autocommit_block():
        for name, target in INDEXES.items():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY {name} ON {target}")


def downgrade() -> None:
    """Drop the indexes, holding off no write."""
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
