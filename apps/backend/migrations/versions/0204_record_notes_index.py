"""Index the notes in the logs of attempts by the span they are about.

A page of a conversation tells what was said of each of its spans, and a note can stand anywhere
after the record that opened its span: the sandbox's measurements of a tool call come minutes later.
Without an index, each span of a page read the whole log of its attempt, which took 24 seconds for
one with 56,000 spans. Notes are few beside the pieces of texts, so only they are indexed.

No row changes. The control plane this release replaces keeps writing, so the index is built
``CONCURRENTLY``, in an autocommit block. A build that is interrupted leaves an invalid index;
running the migration again drops it and builds it again. That control plane serves on this
revision.

The downgrade drops the index, and refuses nothing.

Revision ID: 0204_record_notes_index
Revises: 0203_linked_model_accounts
"""

from __future__ import annotations

from alembic import op

revision = "0204_record_notes_index"
down_revision = "0203_linked_model_accounts"
branch_labels = None
depends_on = None

_INDEX = "idx_agent_records_notes"


def upgrade() -> None:
    """Build the index, holding off no write."""
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX}")
        op.execute(
            f"CREATE INDEX CONCURRENTLY {_INDEX} ON agent_records (attempt_id, no) "
            "WHERE record = 'note'"
        )


def downgrade() -> None:
    """Drop the index, holding off no write."""
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX}")
