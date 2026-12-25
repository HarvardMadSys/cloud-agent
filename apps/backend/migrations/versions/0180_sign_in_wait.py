"""Record that a running attempt waits for its owner to sign in.

A turn on its owner's own subscription waits while its agent is not signed in.
``agent_attempts.waiting_for_sign_in`` says so, for the task lists and the open tabs. The host's
``subscription_sign_in_waiting`` event sets it and ``subscription_signed_in`` clears it; once the
turn ends, nothing reads it.

Adding a column with a constant default changes only the catalog. It takes the table's ``ACCESS
EXCLUSIVE`` lock, for which the revision waits at most ``lock_timeout`` (five seconds) and
otherwise fails with nothing changed. The control plane this release replaces neither writes nor
reads the column. The downgrade drops it.

Revision ID: 0180_sign_in_wait
Revises: 0179_delete_model_key_copies
"""

from __future__ import annotations

from alembic import op

revision = "0180_sign_in_wait"
down_revision = "0179_delete_model_key_copies"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the column; no attempt so far waits."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_attempts "
        "ADD COLUMN IF NOT EXISTS waiting_for_sign_in BOOLEAN NOT NULL DEFAULT FALSE"
    )


def downgrade() -> None:
    """Drop the column."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_attempts DROP COLUMN IF EXISTS waiting_for_sign_in")
