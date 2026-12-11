"""Keep each entry of the saved MCP directory in a row of its own.

The control plane saved the MCP directory it reads from the Registry as one
jsonb array, ``agent_mcp_catalog_snapshots.entries``, and Postgres holds at
most 256 MiB in one jsonb value. On 2026-12-10 the public Registry listed
86,227 servers, 45 MiB of entries, and it was growing by 7,000 to 10,000 a
week: within the year the array would pass the cap, and every save after that
would fail. ``agent_mcp_catalog_entries`` holds one row per entry instead,
numbered by its place in the directory, and the snapshot row keeps the rest:
when, from which Registry and under which settings revision and generation the
directory was saved. A save replaces every row in the transaction that
advances the snapshot row's generation, and a read takes both from one
snapshot of the database, so a reader still sees one complete directory.

The upgrade takes ``agent_mcp_catalog_snapshots``'s ``ACCESS EXCLUSIVE`` lock,
waiting at most ``lock_timeout`` (five seconds) for it, copies the saved
directory into rows in its order, and drops the column. A long transaction
fails the migration, which rolls back with nothing changed and can be applied
again. The control plane this release replaces reads and writes the column:
until its replacement starts, each of its directory syncs fails and is retried,
and it keeps serving the directory it holds. The replacement loads the copy.

The downgrade drops the table and the saved directory with it, and puts the
column back: the earlier release fetches the directory again at its first
sync, as on a new deployment. A directory past what one jsonb value holds
could not go back into the column.

Revision ID: 0150_mcp_catalog_entry_rows
Revises: 0149_email_verification_codes
"""

from __future__ import annotations

from alembic import op

revision = "0150_mcp_catalog_entry_rows"
down_revision = "0149_email_verification_codes"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"
_LOCK_SNAPSHOTS_SQL = "LOCK TABLE agent_mcp_catalog_snapshots IN ACCESS EXCLUSIVE MODE"


def upgrade() -> None:
    """Move each saved entry into a row of ``agent_mcp_catalog_entries``, in order."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_LOCK_SNAPSHOTS_SQL)
    op.execute(
        """
        CREATE TABLE agent_mcp_catalog_entries (
            position INTEGER NOT NULL,
            entry JSONB NOT NULL,
            CONSTRAINT agent_mcp_catalog_entries_position_check CHECK (position >= 0),
            CONSTRAINT agent_mcp_catalog_entries_entry_check CHECK (jsonb_typeof(entry) = 'object'),
            CONSTRAINT agent_mcp_catalog_entries_pkey PRIMARY KEY (position)
        )
        """
    )
    # Only objects were ever saved, and only an object could be served.
    op.execute(
        """
        INSERT INTO agent_mcp_catalog_entries (position, entry)
        SELECT listed.ordinal - 1, listed.entry
        FROM agent_mcp_catalog_snapshots,
             jsonb_array_elements(entries) WITH ORDINALITY AS listed(entry, ordinal)
        WHERE jsonb_typeof(listed.entry) = 'object'
        """
    )
    op.execute("ALTER TABLE agent_mcp_catalog_snapshots DROP COLUMN entries")


def downgrade() -> None:
    """Drop the rows and the saved directory, and put the column back."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_LOCK_SNAPSHOTS_SQL)
    op.execute("DELETE FROM agent_mcp_catalog_snapshots")
    op.execute(
        """
        ALTER TABLE agent_mcp_catalog_snapshots
            ADD COLUMN entries JSONB NOT NULL,
            ADD CONSTRAINT agent_mcp_catalog_snapshots_entries_check
                CHECK (jsonb_typeof(entries) = 'array')
        """
    )
    op.execute("DROP TABLE agent_mcp_catalog_entries")
