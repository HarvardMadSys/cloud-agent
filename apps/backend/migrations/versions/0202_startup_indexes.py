"""Index the attempts by when they began, and the stages of their startups.

The admin pages sum up and list the startups of a time window. Without these, each such read goes
through every attempt, and through every span of the attempts it wants the stages of:

- ``agent_attempts (started_at, id)`` finds the attempts of a window, newest first
- ``agent_spans (attempt_id)``, of the stages named ``startup`` alone, has one entry for each
  attempt, whose length and state every figure is made of
- ``agent_spans (attempt_id)``, of the kind ``stage`` alone, finds an attempt's stages among its
  other spans, which can be thousands

None names a column that changes after its row is written. An update of a span therefore stays
as cheap as it was (a heap-only tuple), which an index with a state or a length would end for
every span of the table.

No row changes. The control plane this release replaces keeps writing, so all are built
``CONCURRENTLY``, in an autocommit block. A build reads its table twice and waits for the
transactions already running to finish. One that is interrupted leaves an invalid index; running
the migration again drops it and builds it again. That control plane serves on this revision.

The downgrade drops the three, and refuses nothing.

Revision ID: 0202_startup_indexes
Revises: 0201_settings_revision_start
"""

from __future__ import annotations

from alembic import op

revision = "0202_startup_indexes"
down_revision = "0201_settings_revision_start"
branch_labels = None
depends_on = None

#: Name -> what it indexes.
INDEXES = {
    "idx_agent_attempts_started": "agent_attempts (started_at, id)",
    "idx_agent_spans_startup": (
        "agent_spans (attempt_id) WHERE kind = 'stage' AND name = 'startup'"
    ),
    "idx_agent_spans_stage": "agent_spans (attempt_id) WHERE kind = 'stage'",
}


def upgrade() -> None:
    """Build the indexes, holding off no write."""
    with op.get_context().autocommit_block():
        for name, target in INDEXES.items():
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY {name} ON {target}")


def downgrade() -> None:
    """Drop the indexes, holding off no write."""
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
