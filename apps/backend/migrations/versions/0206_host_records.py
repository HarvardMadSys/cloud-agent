"""Let a host write the records of its turn, and say what a message of the transcript is a copy of.

``agent_attempts.uploads`` counts the uploads of records that an attempt's host sent. It is empty
for an attempt whose host sends events: each from before this revision, and each that a host of an
earlier release claims.

``agent_thread_messages.source_attempt_id`` and ``source_span`` name the span that a message was
copied from, as ``source_event_id`` names the event for an attempt with those.

All three are empty on every row there is, so the revision rewrites none. It waits for each table at
most ``lock_timeout`` (five seconds) and otherwise fails with nothing changed. The new index has no
rows to begin with, but the table of messages is read through once to build it, during which none
can be added. The control plane this release replaces neither reads nor writes the columns.

The downgrade drops them. A turn whose host writes records cannot go on then, and the log of one
that is over stays.

Revision ID: 0206_host_records
Revises: 0205_context_totals
"""

from __future__ import annotations

from alembic import op

revision = "0206_host_records"
down_revision = "0205_context_totals"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the columns, all empty, and the index of the messages' sources."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_attempts ADD COLUMN uploads INTEGER")
    op.execute(
        "ALTER TABLE agent_thread_messages ADD COLUMN source_attempt_id BIGINT "
        "REFERENCES agent_attempts (id) ON DELETE SET NULL, ADD COLUMN source_span INTEGER"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_agent_thread_messages_source ON agent_thread_messages "
        "(source_attempt_id, source_span) WHERE source_attempt_id IS NOT NULL"
    )


def downgrade() -> None:
    """Drop them."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_thread_messages "
        "DROP COLUMN IF EXISTS source_attempt_id, DROP COLUMN IF EXISTS source_span"
    )
    op.execute("ALTER TABLE agent_attempts DROP COLUMN IF EXISTS uploads")
