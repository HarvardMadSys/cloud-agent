"""Keep the ``Idempotency-Key`` of a message that never became a turn of its own.

A waiting message carries its sender's key, and one that becomes the next turn hands it
to the turn. One that a running turn took, or that its owner deleted, took the key with
it, so a client that sent the message again after a lost answer made a second one.
``agent_spent_message_keys`` keeps the key, the fingerprint of the request and the turn
that took the message, or no turn for a deleted message.

The table starts empty. A message taken or deleted before this revision, or by the
control plane this release replaces, has left no key, so sending it again still makes a
new message.

Creating the table's foreign keys takes a ``SHARE ROW EXCLUSIVE`` lock on
``agent_threads`` and ``agent_jobs``, for which the revision waits at most
``lock_timeout`` (five seconds) and otherwise fails with nothing changed. The table is
empty, so nothing is scanned. The control plane this release replaces neither writes nor
reads it. The downgrade drops it.

Revision ID: 0177_spent_message_keys
Revises: 0176_fork_end_due
"""

from __future__ import annotations

from alembic import op

revision = "0177_spent_message_keys"
down_revision = "0176_fork_end_due"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the keys of messages that a running turn took or their owner deleted."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("""
    CREATE TABLE IF NOT EXISTS agent_spent_message_keys (
        user_id TEXT NOT NULL,
        client_request_id TEXT NOT NULL,
        client_request_fingerprint TEXT NOT NULL,
        thread_id TEXT NOT NULL REFERENCES agent_threads(id) ON DELETE CASCADE,
        job_id TEXT REFERENCES agent_jobs(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (user_id, client_request_id)
    )
    """)
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_spent_message_keys_thread "
        "ON agent_spent_message_keys (thread_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_spent_message_keys_job "
        "ON agent_spent_message_keys (job_id) WHERE job_id IS NOT NULL"
    )


def downgrade() -> None:
    """Drop the kept keys."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE IF EXISTS agent_spent_message_keys")
