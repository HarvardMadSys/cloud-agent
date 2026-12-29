"""Keep how a host decided that a settled turn ends.

``agent_jobs.settled_outcome`` is the state and the detail that a turn's host gives as the turn
settles: ``{"state": "succeeded", "detail": "..."}``. Its finish says the same later. If the lease
expires in between, the turn ends as the column says.

It is empty for every row when this revision runs, and stays so for a turn that has not settled or
whose host is older. An expired lease then fails a settled turn, as before.

Adding a nullable column changes only the catalog. It takes the table's ``ACCESS EXCLUSIVE`` lock,
for which the revision waits at most ``lock_timeout`` (five seconds) and otherwise fails with
nothing changed. The control plane this release replaces neither writes nor reads it. The downgrade
drops it.

Revision ID: 0200_settled_outcome
Revises: 0199_announcement_request_key
"""

from __future__ import annotations

from alembic import op

revision = "0200_settled_outcome"
down_revision = "0199_announcement_request_key"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the outcome, empty for every turn."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_jobs ADD COLUMN IF NOT EXISTS settled_outcome JSONB")


def downgrade() -> None:
    """Drop the column."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_jobs DROP COLUMN IF EXISTS settled_outcome")
