"""Record that an account's owner closed it, not an administrator.

``agent_local_accounts.self_closed`` lets an owner who closed an account link its sign-in
provider to another account of theirs. An account an administrator closed keeps its link until it
is erased. Accounts already closed when this revision runs count as closed by an administrator,
since the row did not say.

The column has a constant default, so adding it changes only the catalog. It takes the table's
``ACCESS EXCLUSIVE`` lock, for which the revision waits at most ``lock_timeout`` (five seconds) and
otherwise fails with nothing changed. The control plane this release replaces neither writes nor
reads it. The downgrade drops it.

Revision ID: 0193_self_closed
Revises: 0192_trajectory_times
"""

from __future__ import annotations

from alembic import op

revision = "0193_self_closed"
down_revision = "0192_trajectory_times"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the flag, false for every account."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_local_accounts "
        "ADD COLUMN IF NOT EXISTS self_closed BOOLEAN DEFAULT FALSE NOT NULL"
    )


def downgrade() -> None:
    """Drop the column."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_local_accounts DROP COLUMN IF EXISTS self_closed")
