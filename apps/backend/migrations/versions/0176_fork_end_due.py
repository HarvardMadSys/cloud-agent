"""Keep when a Fork that was given up is failed without its host's word.

A Fork whose answer from the host was lost holds back its chat's next message until
the host confirms that the Fork is over. A host that never does must not hold the chat
for good. ``agent_session_forks.end_due_at`` is set once, when the Fork is given up, and
the reaper fails the Fork at that time. No later write moves it, unlike ``updated_at``,
which every request to the host sets. ``created_at`` cannot stand in for it: a repeated
request can go on with a Fork that is almost old enough to be failed, and its host may
then still be working on it.

It is empty for every Fork when this revision runs, and those are failed 15 minutes after
their last request, as before.

Adding a nullable column changes only the catalog. It takes the table's ``ACCESS
EXCLUSIVE`` lock, for which the revision waits at most ``lock_timeout`` (five seconds)
and otherwise fails with nothing changed. The control plane this release replaces neither
writes nor reads the column. The downgrade drops it.

Revision ID: 0176_fork_end_due
Revises: 0175_checkpoint_invalid_reports
"""

from __future__ import annotations

from alembic import op

revision = "0176_fork_end_due"
down_revision = "0175_checkpoint_invalid_reports"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the time a given-up Fork is failed, none for the Forks that exist."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_session_forks ADD COLUMN IF NOT EXISTS end_due_at TIMESTAMPTZ")


def downgrade() -> None:
    """Drop the time a given-up Fork is failed."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_session_forks DROP COLUMN IF EXISTS end_due_at")
