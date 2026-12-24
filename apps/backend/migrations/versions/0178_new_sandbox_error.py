"""Record why a host takes no turn that needs a new sandbox.

A host whose sandbox storage is below its reserve still runs the chats whose sandboxes it holds.
``agent_runner_hosts.launch_error`` says that a host claims nothing, and the autoscaled pool closes
such a host to every claim, so this needs a column of its own. ``new_sandbox_error`` holds the
host's own words. NULL and an empty text both mean that the host takes new sandboxes.

Each heartbeat replaces the value, also one that leaves the field out, as a host of an earlier
release does. So it never outlives the host's own report.

Adding a nullable column without a default changes only the catalog. It takes the table's ``ACCESS
EXCLUSIVE`` lock, for which the revision waits at most ``lock_timeout`` (five seconds) and
otherwise fails with nothing changed. The control plane this release replaces neither writes nor
reads the column. The downgrade drops it.

Revision ID: 0178_new_sandbox_error
Revises: 0177_spent_message_keys
"""

from __future__ import annotations

from alembic import op

revision = "0178_new_sandbox_error"
down_revision = "0177_spent_message_keys"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the reason, unknown for every host until its next heartbeat."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_runner_hosts ADD COLUMN IF NOT EXISTS new_sandbox_error TEXT")


def downgrade() -> None:
    """Drop the reason."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_runner_hosts DROP COLUMN IF EXISTS new_sandbox_error")
