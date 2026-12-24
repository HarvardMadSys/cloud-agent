"""Delete the copies kept of owners' model keys.

Each key handed to a sandbox group left an encrypted copy in
``agent_model_connection_scan_keys``, which stayed after its owner replaced the key or
deleted the connection. Nothing reads the copies, and the service no longer makes them.

It locks only the rows it deletes, which no request needs. It waits at most
``lock_timeout`` (five seconds) for each lock and otherwise fails with nothing changed. The
control plane this release replaces serves on this revision, but still makes copies until
its replacement does, so a later revision drops the table: the upgrade notes give the
statement to run once that control plane is gone, and a test keeps the two the same.

The deleted copies cannot be restored: the downgrade changes nothing.

Revision ID: 0179_delete_model_key_copies
Revises: 0178_new_sandbox_error
"""

from __future__ import annotations

from alembic import op

revision = "0179_delete_model_key_copies"
down_revision = "0178_new_sandbox_error"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

#: What the upgrade runs, and what the upgrade notes tell an operator to run again.
STATEMENT = "DELETE FROM agent_model_connection_scan_keys"


def upgrade() -> None:
    """Delete every copy."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(STATEMENT)


def downgrade() -> None:
    """Change nothing: the deleted copies cannot be restored."""
