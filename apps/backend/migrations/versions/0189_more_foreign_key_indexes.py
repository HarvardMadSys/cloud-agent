"""Index five more foreign keys an erasure checks.

Deleting a row makes PostgreSQL look for rows that still reference it.
``0172_foreign_key_indexes`` indexed four of the foreign keys that erasing an
account checks. Five others had none that starts with their column, so each
deleted row read the whole referencing table, or a whole index of it:

- ``agent_sandboxes (restore_checkpoint_id)``, for each checkpoint
- ``agent_superseded_container_removals (sandbox_id)``, for each sandbox
- ``agent_attempt_incident_marks (thread_id)`` and
  ``agent_environment_action_runs (thread_id)``, for each conversation
- ``agent_thread_sandbox_memberships (fork_operation_id)``, for each Fork

Where the column may be NULL, only the rows that have a reference are indexed.

No row changes. The control plane this release replaces keeps writing, so every
index is built ``CONCURRENTLY``, in an autocommit block. A build reads its table
twice and waits for the transactions already running to finish. One that is
interrupted leaves an invalid index; running the migration again drops it and
builds it again. That control plane serves on this revision.

The downgrade drops the five, and refuses nothing.

Revision ID: 0189_more_foreign_key_indexes
Revises: 0188_file_restores
"""

from __future__ import annotations

from alembic import op

revision = "0189_more_foreign_key_indexes"
down_revision = "0188_file_restores"
branch_labels = None
depends_on = None

#: Name -> what it indexes.
INDEXES = {
    "idx_agent_sandboxes_restore_checkpoint": (
        "agent_sandboxes (restore_checkpoint_id) WHERE restore_checkpoint_id IS NOT NULL"
    ),
    "idx_agent_superseded_container_removals_sandbox": (
        "agent_superseded_container_removals (sandbox_id)"
    ),
    "idx_agent_environment_action_runs_thread": "agent_environment_action_runs (thread_id)",
    "idx_agent_attempt_incident_marks_thread": "agent_attempt_incident_marks (thread_id)",
    "idx_agent_memberships_fork_operation": (
        "agent_thread_sandbox_memberships (fork_operation_id) WHERE fork_operation_id IS NOT NULL"
    ),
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
