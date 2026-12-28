"""Keep when the operator was told that ending an account's work does not finish.

``agent_local_access_terminations.reported_at`` is the last time the alert of a record that
stays open was delivered: none is lost when a delivery fails or the control plane stops, and
none is repeated by another control plane. It is empty for every row when this revision runs.

Adding a nullable column changes only the catalog. It takes the table's ``ACCESS EXCLUSIVE``
lock, for which the revision waits at most ``lock_timeout`` (five seconds) and otherwise fails
with nothing changed. The control plane this release replaces neither writes nor reads it.
The downgrade drops it.

Revision ID: 0190_termination_reported
Revises: 0189_more_foreign_key_indexes
"""

from __future__ import annotations

from alembic import op

revision = "0190_termination_reported"
down_revision = "0189_more_foreign_key_indexes"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the time of the last delivered alert, none for any record."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_local_access_terminations "
        "ADD COLUMN IF NOT EXISTS reported_at TIMESTAMPTZ"
    )


def downgrade() -> None:
    """Drop the column."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_local_access_terminations DROP COLUMN IF EXISTS reported_at")
