"""Record which saved state of the files a turn began with.

A server can save a sandbox's files before each turn, so that their owner can put them back.
``agent_jobs.files_point`` names that state, and ``files_point_reason`` says why a turn has none.

Both are empty for every row when this revision runs, and for every turn while an admin has
restore points off. Adding a nullable column changes only the catalog. It takes the table's
``ACCESS EXCLUSIVE`` lock, for which the revision waits at most ``lock_timeout`` (five seconds)
and otherwise fails with nothing changed. The downgrade drops them: the saved states then stay
in the sandboxes, unused, until those are deleted.

Revision ID: 0187_files_point
Revises: 0186_project_env_and_memory
"""

from __future__ import annotations

from alembic import op

revision = "0187_files_point"
down_revision = "0186_project_env_and_memory"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the point and the reason, none for any row."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_jobs ADD COLUMN IF NOT EXISTS files_point TEXT, "
        "ADD COLUMN IF NOT EXISTS files_point_reason TEXT"
    )


def downgrade() -> None:
    """Drop both columns."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_jobs "
        "DROP COLUMN IF EXISTS files_point, DROP COLUMN IF EXISTS files_point_reason"
    )
