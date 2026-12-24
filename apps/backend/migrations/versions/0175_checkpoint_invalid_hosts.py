"""Keep which hosts found a sandbox's checkpoint invalid.

A sandbox whose checkpoint is invalid can never be restored, so it is marked
``lost`` and its chats end. The host that says so may be wrong: a bad disk or bad
memory gives the same result. ``agent_sandboxes.checkpoint_invalid_hosts`` holds
the host of each such report since the sandbox last ran, so that a sandbox is
marked ``lost`` only when two different hosts gave one, or, while no other host
is online, the same host several times. It is emptied where ``restore_attempts``
is set to 0.

It is empty for every sandbox when this revision runs. A sandbox that is failing
its restores then goes on as before, and its reports are counted from there.

Adding a column with a constant default changes only the catalog. It takes the
table's ``ACCESS EXCLUSIVE`` lock, for which the revision waits at most
``lock_timeout`` (five seconds) and otherwise fails with nothing changed. The
control plane this release replaces neither writes nor reads the column. The
downgrade drops it.

Revision ID: 0175_checkpoint_invalid_hosts
Revises: 0174_deletion_composite_sha256
"""

from __future__ import annotations

from alembic import op

revision = "0175_checkpoint_invalid_hosts"
down_revision = "0174_deletion_composite_sha256"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the hosts' reports, none for the sandboxes that exist."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_sandboxes
            ADD COLUMN IF NOT EXISTS checkpoint_invalid_hosts TEXT[] DEFAULT '{}' NOT NULL
        """
    )


def downgrade() -> None:
    """Drop the hosts' reports."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_sandboxes DROP COLUMN IF EXISTS checkpoint_invalid_hosts")
