"""Mark the conversations a side chat made, so the task lists leave them out.

A workspace's Side chat and Review tabs each open a Fork of the conversation
beside them. The Fork was an ordinary conversation, so every side chat added a
row with its source's title to the owner's task list (#1691).
``agent_threads.side_chat_of`` names the conversation a side chat was opened
beside (its source, or its source's own source when the source is a side chat
itself), and is ``NULL`` for every other conversation. The owner's lists of
conversations, projects, jobs and sessions leave a side chat out; archiving,
restoring or deleting its conversation does the same to it, so nothing the
owner cannot see is left behind.

The foreign key ``(side_chat_of, user_id)`` keeps a side chat with its owner's
own conversation. Conversations are never removed, only marked deleted, so it
never blocks a write. ``idx_agent_threads_side_chats`` finds a conversation's
side chats for the archive and the delete.

Adding a column without a default changes only the catalog; validating the
foreign key reads the table once, and building the partial index reads it
again, both while ``agent_threads`` is locked against writes. Each lock is
waited for at most ``lock_timeout`` (five seconds): a long transaction fails
the migration, which rolls back with nothing changed. Every existing
conversation stays listed: none is marked. The control plane this release
replaces neither writes nor reads the column.

The downgrade drops the column, its key and its index, and lists the side
chats again.

Revision ID: 0160_side_chat_threads
Revises: 0159_provided_model_notes
"""

from __future__ import annotations

from alembic import op

revision = "0160_side_chat_threads"
down_revision = "0159_provided_model_notes"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the side chat's source conversation, unset on every conversation."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_threads
            ADD COLUMN IF NOT EXISTS side_chat_of TEXT,
            DROP CONSTRAINT IF EXISTS fk_agent_threads_side_chat_of,
            ADD CONSTRAINT fk_agent_threads_side_chat_of
                FOREIGN KEY (side_chat_of, user_id) REFERENCES agent_threads (id, user_id),
            DROP CONSTRAINT IF EXISTS ck_agent_threads_side_chat_of,
            ADD CONSTRAINT ck_agent_threads_side_chat_of CHECK (side_chat_of <> id)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_agent_threads_side_chats
            ON agent_threads (side_chat_of) WHERE side_chat_of IS NOT NULL
        """
    )


def downgrade() -> None:
    """Drop the mark; side chats are listed as conversations again."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP INDEX IF EXISTS idx_agent_threads_side_chats")
    op.execute(
        """
        ALTER TABLE agent_threads
            DROP CONSTRAINT IF EXISTS ck_agent_threads_side_chat_of,
            DROP CONSTRAINT IF EXISTS fk_agent_threads_side_chat_of,
            DROP COLUMN IF EXISTS side_chat_of
        """
    )
