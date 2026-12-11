"""Stop accepting ``migration`` as the source of a sandbox event.

Only a revision of the chain ``0141_schema_baseline`` replaced wrote it: one
``current_state_imported`` event for each sandbox group a database already
held when that revision ran. No code writes such an event, and no database at
``0141`` holds one; staging, built after that revision, never had any. The
source ``CHECK`` keeps only the sources that are written: ``system``,
``admin`` and ``host``. The control plane this release replaces writes no
other, so it serves on this revision until its replacement does.

Replacing the ``CHECK`` takes the table's ``ACCESS EXCLUSIVE`` lock and reads
the table once to validate it. Sandbox events are written on every sandbox
transition, so the revision waits at most ``lock_timeout`` (five seconds) for
the lock: a long transaction fails the migration, which rolls back with
nothing changed and can be applied again.

The downgrade accepts ``migration`` again.

Revision ID: 0143_drop_migration_event_source
Revises: 0142_drop_retired_schema
"""

from __future__ import annotations

from alembic import op

revision = "0143_drop_migration_event_source"
down_revision = "0142_drop_retired_schema"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def _replace_source_check(sources: str) -> None:
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        f"""
        ALTER TABLE agent_sandbox_events
            DROP CONSTRAINT agent_sandbox_events_source_check,
            ADD CONSTRAINT agent_sandbox_events_source_check CHECK (source IN ({sources}))
        """
    )


def upgrade() -> None:
    """Accept only the sources an event is written with."""
    _replace_source_check("'system', 'admin', 'host'")


def downgrade() -> None:
    """Accept ``migration`` again."""
    _replace_source_check("'system', 'admin', 'host', 'migration'")
