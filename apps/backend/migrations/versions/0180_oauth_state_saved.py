"""Record which authorization a saved connection came from.

The page a provider sends the owner back to may never hear whether its connect was saved: the
answer can be lost, or come too late. That the owner is connected does not say so, because an
earlier connection looks the same. ``agent_oauth_states.saved_at`` is set on the state of the
authorization whose connection was stored, so the page can ask about its own.

NULL means that nothing was stored for this state, or that a control plane of an earlier release
stored it. The page then says that the connection was not confirmed.

Adding a nullable column without a default changes only the catalog. It takes the table's ``ACCESS
EXCLUSIVE`` lock, for which the revision waits at most ``lock_timeout`` (five seconds) and
otherwise fails with nothing changed. The control plane this release replaces neither writes nor
reads the column. The downgrade drops it.

Revision ID: 0180_oauth_state_saved
Revises: 0179_delete_model_key_copies
"""

from __future__ import annotations

from alembic import op

revision = "0180_oauth_state_saved"
down_revision = "0179_delete_model_key_copies"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the time a state's connection was stored, unknown for the states that exist."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_oauth_states ADD COLUMN IF NOT EXISTS saved_at TIMESTAMPTZ")


def downgrade() -> None:
    """Drop the time a state's connection was stored."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_oauth_states DROP COLUMN IF EXISTS saved_at")
