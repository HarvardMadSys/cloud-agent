"""Keep when each loop of a host last succeeded.

``agent_runner_hosts.host_loops`` maps the name of a loop to the second since 1970, by the
control plane's clock, of its last success. The host's heartbeat reports the ages, and the
metrics endpoint serves the times.

The column has a constant default, so adding it rewrites no row. It waits at most
``lock_timeout`` (five seconds) for the table, or fails with nothing changed. The control
plane this release replaces serves on this revision and leaves the column alone. The
downgrade drops it; the next heartbeats fill it again after an upgrade.

Revision ID: 0197_host_loops
Revises: 0196_configuration_revisions
"""

from __future__ import annotations

from alembic import op

revision = "0197_host_loops"
down_revision = "0196_configuration_revisions"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the column, empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_runner_hosts "
        "ADD COLUMN IF NOT EXISTS host_loops JSONB NOT NULL DEFAULT '{}'::jsonb"
    )


def downgrade() -> None:
    """Drop the column."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_runner_hosts DROP COLUMN IF EXISTS host_loops")
