"""Record which host a snapshot's stored object was handed to for deletion.

Revision ID: 0137_snapshot_deletion_host
Revises: 0136_drop_sandbox_snapshot_state

A snapshot being retired waits in ``deleting`` until a host deletes its object
from the bucket and confirms. Any enrolled host could confirm any snapshot,
including one it was never handed, which closed the row while its object
stayed in the bucket and was never tried again. ``deletion_host`` names the
host the deletion was last handed to, and only that host's confirmation closes
the row; handing it out again names the new host.

The column is nullable and has no default, so adding it rewrites no row and
holds the table's lock only for the catalog change. A row already in
``deleting`` has no host until it is next handed out, at most one deletion
pass later. A control plane from before this revision neither reads nor
writes the column. The downgrade drops it.
"""

from __future__ import annotations

from alembic import op

revision = "0137_snapshot_deletion_host"
down_revision = "0136_drop_sandbox_snapshot_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the nullable column; rows already deleting gain a host when next handed out."""
    op.execute("ALTER TABLE agent_environment_snapshots ADD COLUMN deletion_host TEXT")


def downgrade() -> None:
    """Drop the column; any host may confirm again."""
    op.execute("ALTER TABLE agent_environment_snapshots DROP COLUMN deletion_host")
