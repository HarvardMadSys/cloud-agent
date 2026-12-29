"""Record when each event, tool call and process of a turn began, and the release that ran it.

``agent_job_events.occurred_at`` is when an event happened, by the clock of the server that ran the
turn; ``created_at`` stays the time its row was stored. ``started_at`` on
``agent_tool_call_resources`` and ``agent_process_observations`` goes with the ``duration_ms`` beside
it. ``agent_attempts.deployment_sha`` is the control plane's release when the attempt was claimed.

All are empty for every row when this revision runs, and nothing fills them later: these times were
not kept. Adding a nullable column changes only the catalog. It takes each table's
``ACCESS EXCLUSIVE`` lock, for which the revision waits at most ``lock_timeout`` (five seconds) and
otherwise fails with nothing changed. The control plane this release replaces neither writes nor
reads the columns. The downgrade drops them, and the times with them.

Revision ID: 0192_trajectory_times
Revises: 0191_host_moved_in
"""

from __future__ import annotations

from alembic import op

revision = "0192_trajectory_times"
down_revision = "0191_host_moved_in"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_COLUMNS = (
    ("agent_attempts", "deployment_sha", "TEXT"),
    ("agent_job_events", "occurred_at", "TIMESTAMPTZ"),
    ("agent_tool_call_resources", "started_at", "TIMESTAMPTZ"),
    ("agent_process_observations", "started_at", "TIMESTAMPTZ"),
)


def upgrade() -> None:
    """Add the columns, empty for every row."""
    op.execute(_LOCK_TIMEOUT_SQL)
    for table, column, kind in _COLUMNS:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {kind}")


def downgrade() -> None:
    """Drop the columns."""
    op.execute(_LOCK_TIMEOUT_SQL)
    for table, column, _ in reversed(_COLUMNS):
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}")
