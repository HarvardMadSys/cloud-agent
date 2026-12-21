"""Hold memories imported from sandbox notes until their owner approves them.

A note Claude Code keeps in a chat's sandbox can be written by anything that
runs as the member, so a memory imported from it now waits, ``pending``, until
the repository's owner approves it
(``docs/agents/specs/2026-12-12-sandbox-memory-import.md``). A pending memory
is shown to its owner and to no task.

- ``ck_agent_memories_status`` accepts ``pending`` beside ``active`` and
  ``archived``. ``ck_agent_memories_archived`` already keeps ``archived_at``
  ``NULL`` for it.
- Every active imported memory (``origin = 'native'``) becomes pending: none
  was approved, so none reaches a task again until its owner approves it.

The constraint swap validates every row under the table's lock, which every
claim's memory read waits for, so the revision waits at most ``lock_timeout``
(five seconds) for it: a long transaction fails the migration, which rolls
back with nothing changed and can be applied again. The control plane this
release replaces reads only ``active`` memories for tasks and lists, so on
this revision it serves without the pending memories, and imports new ones as
active until its replacement does.

The downgrade archives every pending memory, so none reaches a task that its
owner did not approve, and the owner can still restore it.

Revision ID: 0160_pending_native_memories
Revises: 0159_provided_model_notes
"""

from __future__ import annotations

from alembic import op

revision = "0160_pending_native_memories"
down_revision = "0159_provided_model_notes"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def _replace_status_check(statuses: str) -> None:
    op.execute(
        f"""
        ALTER TABLE agent_memories
            DROP CONSTRAINT ck_agent_memories_status,
            ADD CONSTRAINT ck_agent_memories_status CHECK (status IN ({statuses}))
        """
    )


def upgrade() -> None:
    """Accept pending memories, and hold every imported one until its owner approves it."""
    op.execute(_LOCK_TIMEOUT_SQL)
    _replace_status_check("'active', 'archived', 'pending'")
    op.execute(
        """
        UPDATE agent_memories
        SET status = 'pending', version = version + 1, updated_at = clock_timestamp()
        WHERE status = 'active' AND origin = 'native'
        """
    )


def downgrade() -> None:
    """Archive every pending memory, which the previous revision cannot hold."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        UPDATE agent_memories
        SET status = 'archived', archived_at = clock_timestamp(),
            version = version + 1, updated_at = clock_timestamp()
        WHERE status = 'pending'
        """
    )
    _replace_status_check("'active', 'archived'")
