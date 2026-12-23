"""Keep what S3 answers as the SHA-256 of an archive stored in parts.

Before a sandbox's container is removed, the control plane compares S3's own
checksum of the stored archive with ``deletion_sha256``, and does so again when
it retries the removal. An archive over 5 GiB cannot be stored with a single
PUT, and S3 has no SHA-256 of the whole of an object stored in parts: it answers
one over the parts' SHA-256 digests, followed by ``-`` and their number.
``deletion_composite_sha256`` holds that value for such an archive.
``deletion_sha256`` stays the SHA-256 of the whole archive.

The column is ``NULL`` for every archive stored before this revision, with a
single PUT. S3 answers ``deletion_sha256`` itself for those, and a retry checks
that, as before.

Adding a column without a default changes only the catalog. The new ``CHECK`` is
validated by reading the table once under its ``ACCESS EXCLUSIVE`` lock, for
which the revision waits at most ``lock_timeout`` (five seconds) and otherwise
fails with nothing changed. The table holds one row per sandbox. The control
plane this release replaces neither writes nor reads the column.

The downgrade drops the column. A control plane of that release cannot verify an
archive stored in parts, so it keeps retrying the removal of a container whose
archive this release had already recorded.

Revision ID: 0174_deletion_composite_sha256
Revises: 0173_drop_mcp_approvals
"""

from __future__ import annotations

from alembic import op

revision = "0174_deletion_composite_sha256"
down_revision = "0173_drop_mcp_approvals"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the checksum of archives stored in parts, unset for those already stored."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_sandboxes
            ADD COLUMN IF NOT EXISTS deletion_composite_sha256 TEXT,
            DROP CONSTRAINT IF EXISTS agent_sandboxes_deletion_composite_sha256_check,
            ADD CONSTRAINT agent_sandboxes_deletion_composite_sha256_check
                CHECK (deletion_composite_sha256 ~ '^[A-Za-z0-9+/]{43}=-[1-9][0-9]{0,4}$')
        """
    )


def downgrade() -> None:
    """Drop the checksums of archives stored in parts."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_sandboxes
            DROP CONSTRAINT IF EXISTS agent_sandboxes_deletion_composite_sha256_check,
            DROP COLUMN IF EXISTS deletion_composite_sha256
        """
    )
