"""Let a create of an announcement be tried again without sending it twice, and store its outcome.

``agent_local_broadcasts.request_key`` is the key the caller chose for one message. It is unique, so
of two requests with one key only the first creates a message. It is empty for every row when this
revision runs, and for a message created without a key, as the control plane this release replaces
does; empty keys do not conflict.

``sent_count``, ``failed_count`` and ``skipped_count`` are how many recipients ended in each way.
They are set when a message is finished, so that a list does not count its recipients again, and
here for those finished before. Empty means that they are to be counted: for a message that is still
going out, and for one that the control plane this release replaces finishes.

The table has one row for each announcement, so the index is built and the counts are set within the
migration; counting reads the recipients of every finished message once (about 3 s for 20 messages
to 100,000 accounts each, on a busy machine). The revision waits at most ``lock_timeout`` (five
seconds) for the table's ``ACCESS EXCLUSIVE`` lock, otherwise fails with nothing changed, and holds
it to its end. The downgrade drops the columns, and the keys and counts with them.

Revision ID: 0199_announcement_request_key
Revises: 0198_drop_unused_tables
"""

from __future__ import annotations

from alembic import op

revision = "0199_announcement_request_key"
down_revision = "0198_drop_unused_tables"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the key, empty for every row, its unique index, and the counts."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_local_broadcasts ADD COLUMN IF NOT EXISTS request_key TEXT")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS agent_local_broadcasts_request_key_key "
        "ON agent_local_broadcasts (request_key)"
    )
    op.execute(
        "ALTER TABLE agent_local_broadcasts "
        "ADD COLUMN IF NOT EXISTS sent_count INTEGER, "
        "ADD COLUMN IF NOT EXISTS failed_count INTEGER, "
        "ADD COLUMN IF NOT EXISTS skipped_count INTEGER"
    )
    op.execute(
        """
        UPDATE agent_local_broadcasts b
        SET sent_count = coalesce(o.sent, 0), failed_count = coalesce(o.failed, 0),
            skipped_count = coalesce(o.skipped, 0)
        FROM agent_local_broadcasts f
        LEFT JOIN (
            SELECT broadcast_id, count(*) FILTER (WHERE status = 'sent') AS sent,
                   count(*) FILTER (WHERE status = 'failed') AS failed,
                   count(*) FILTER (WHERE status = 'skipped') AS skipped
            FROM agent_local_broadcast_recipients GROUP BY broadcast_id
        ) o ON o.broadcast_id = f.id
        WHERE b.id = f.id AND f.status IN ('sent', 'failed')
        """
    )


def downgrade() -> None:
    """Drop the counts, and the key with its index."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_local_broadcasts DROP COLUMN IF EXISTS request_key, "
        "DROP COLUMN IF EXISTS sent_count, DROP COLUMN IF EXISTS failed_count, "
        "DROP COLUMN IF EXISTS skipped_count"
    )
