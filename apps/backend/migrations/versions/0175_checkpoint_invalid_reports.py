"""Keep which hosts found a sandbox's checkpoint invalid, since when and how often.

A sandbox whose checkpoint is invalid can never be restored, so it is marked
``lost`` and its chats end. The host that says so may be wrong: a bad disk or bad
memory gives the same result, and so does an object store that answers "not
found" for a while. ``agent_sandboxes.checkpoint_invalid_reports`` maps each host
that reported it since the sandbox last ran to ``first``, when it first did
(seconds since 1970), and ``count``, how often. From these the control plane
decides when to mark the sandbox ``lost``. It is emptied where
``restore_attempts`` is set to 0, and by a restore that could read the checkpoint.

It is empty for every sandbox when this revision runs. A sandbox that is failing
its restores then goes on as before, and its reports are counted from there.

Adding a column with a constant default changes only the catalog. It takes the
table's ``ACCESS EXCLUSIVE`` lock, for which the revision waits at most
``lock_timeout`` (five seconds) and otherwise fails with nothing changed. The
control plane this release replaces neither writes nor reads the column. The
downgrade drops it.

Revision ID: 0175_checkpoint_invalid_reports
Revises: 0174_deletion_composite_sha256
"""

from __future__ import annotations

from alembic import op

revision = "0175_checkpoint_invalid_reports"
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
            ADD COLUMN IF NOT EXISTS checkpoint_invalid_reports JSONB DEFAULT '{}'::jsonb NOT NULL
        """
    )


def downgrade() -> None:
    """Drop the hosts' reports."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_sandboxes DROP COLUMN IF EXISTS checkpoint_invalid_reports")
