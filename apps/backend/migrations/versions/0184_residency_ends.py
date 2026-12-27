"""Keep when a stopped turn's residency ends, and why the turn was stopped.

A change that takes a residency's right to run away, such as a new key of its model
connection, stops the chat's running turn first and lets it settle.
``agent_thread_sandbox_memberships.residency_ends_at`` is set then: the residency is released
when the turn has ended, or at that time. ``residency_ends_generation`` names the residency
that this is about: the control plane this release replaces gives a chat its next residency
without clearing either column. ``agent_jobs.stop_reason`` is what the turn then
says, since its host knows only that it was stopped.

All are empty for every row when this revision runs. Adding a nullable column changes only
the catalog. It takes the table's ``ACCESS EXCLUSIVE`` lock, for which the revision waits at
most ``lock_timeout`` (five seconds) and otherwise fails with nothing changed. The index holds
only the marked rows, so building it reads the memberships once and writes nothing. The
control plane this release replaces neither writes nor reads the columns. The downgrade drops
them: a turn being stopped then keeps its residency until it is released otherwise.

Revision ID: 0184_residency_ends
Revises: 0183_kept_login_signed_in_at
"""

from __future__ import annotations

from alembic import op

revision = "0184_residency_ends"
down_revision = "0183_kept_login_signed_in_at"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the time a residency ends and the reason a turn was stopped, none for any row."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_jobs ADD COLUMN IF NOT EXISTS stop_reason TEXT")
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "ADD COLUMN IF NOT EXISTS residency_ends_at TIMESTAMPTZ, "
        "ADD COLUMN IF NOT EXISTS residency_ends_generation BIGINT"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_memberships_residency_ends "
        "ON agent_thread_sandbox_memberships (thread_id) WHERE residency_ends_at IS NOT NULL"
    )


def downgrade() -> None:
    """Drop the columns, and the index with them."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "DROP COLUMN IF EXISTS residency_ends_at, DROP COLUMN IF EXISTS residency_ends_generation"
    )
    op.execute("ALTER TABLE agent_jobs DROP COLUMN IF EXISTS stop_reason")
