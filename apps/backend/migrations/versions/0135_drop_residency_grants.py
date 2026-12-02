"""Drop what the Gateway's inference grants left in the schema.

A residency once carried a Gateway grant, and the schema kept track of it in
five places: the membership's ``residency_grant_id`` and
``residency_binding_id`` (``0004`` moved them there), the grants a Fork's
rotation replaced (``agent_session_forks.previous_source_grant_id`` and
``previous_target_grant_id``), an attempt's own (``agent_attempts.grant_id``),
and ``agent_attempt_ledger``, which copied each admitted attempt's grant so a
worker could read its usage from the Gateway. The grants went with the Gateway
(AGENTS.md §5). Every residency minted since sets the two membership columns to
NULL, nothing writes the other columns, and the ledger copies only a grant that
is set, so nothing has been written to it either. The ledger's refresh wake-up
went in ``0133``; its two ``usage`` triggers stayed, and nothing they could fire
on happens. The Usage pages read what the agents report, and the control plane
sends the owner's ``usage`` hint itself.

This drops the ledger, with those two triggers and their function
``agent_notify_usage_changed``, the five columns, and the index on
``agent_attempts.grant_id``. Whatever an earlier release left in them is lost;
nothing reads it. A control plane from before this revision writes the
membership columns whenever it opens a residency: while one still serves, no
turn can start a member process.

Each drop changes only the catalog, under its table's ``ACCESS EXCLUSIVE``
lock. Attempts and memberships are written on every lease renewal, so the
revision waits at most ``lock_timeout`` (five seconds) for each lock: a long
transaction holding one fails the migration, which rolls back with nothing
changed and can be applied again, instead of stalling every renewal behind it.

The downgrade puts the table, its indexes, triggers and function, the columns
and the index back, empty.

Revision ID: 0135_drop_residency_grants
Revises: 0134_finish_late_settings_import
"""

from __future__ import annotations

from alembic import op

revision = "0135_drop_residency_grants"
down_revision = "0134_finish_late_settings_import"
branch_labels = None
depends_on = None

#: The longest either direction waits for a table's lock. ``LOCAL``: it ends
#: with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Drop the ledger, its trigger function, and the grant columns."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE agent_attempt_ledger")
    op.execute("DROP FUNCTION agent_notify_usage_changed()")
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "DROP COLUMN residency_grant_id, DROP COLUMN residency_binding_id"
    )
    op.execute(
        "ALTER TABLE agent_session_forks "
        "DROP COLUMN previous_source_grant_id, DROP COLUMN previous_target_grant_id"
    )
    op.execute("DROP INDEX idx_agent_attempts_grant")
    op.execute("ALTER TABLE agent_attempts DROP COLUMN grant_id")


def downgrade() -> None:
    """Put the columns, the ledger and its usage triggers back, empty."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_attempts ADD COLUMN grant_id TEXT")
    op.execute(
        "CREATE INDEX idx_agent_attempts_grant ON agent_attempts (grant_id) "
        "WHERE grant_id IS NOT NULL"
    )
    op.execute(
        "ALTER TABLE agent_session_forks "
        "ADD COLUMN previous_source_grant_id TEXT, ADD COLUMN previous_target_grant_id TEXT"
    )
    op.execute(
        "ALTER TABLE agent_thread_sandbox_memberships "
        "ADD COLUMN residency_grant_id TEXT, ADD COLUMN residency_binding_id TEXT"
    )
    op.execute(
        """
        CREATE TABLE agent_attempt_ledger (
            id BIGSERIAL PRIMARY KEY,
            attempt_id BIGINT NOT NULL REFERENCES agent_attempts (id) ON DELETE CASCADE,
            grant_id TEXT NOT NULL,
            residency_generation BIGINT NOT NULL CHECK (residency_generation > 0),
            binding_id TEXT NOT NULL,
            window_since TIMESTAMPTZ NOT NULL,
            snapshot JSONB,
            queried_at TIMESTAMPTZ,
            last_error_code TEXT,
            next_refresh_at TIMESTAMPTZ,
            last_refresh_attempt_at TIMESTAMPTZ,
            refresh_generation BIGINT NOT NULL DEFAULT 0 CHECK (refresh_generation >= 0),
            refresh_lease_expires_at TIMESTAMPTZ,
            terminal_refresh_count INTEGER NOT NULL DEFAULT 0
                CHECK (terminal_refresh_count >= 0),
            CONSTRAINT uq_agent_attempt_ledger_grant UNIQUE (attempt_id, grant_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_agent_attempt_ledger_due ON agent_attempt_ledger (next_refresh_at) "
        "WHERE next_refresh_at IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX idx_agent_attempt_ledger_initial ON agent_attempt_ledger (attempt_id) "
        "WHERE terminal_refresh_count = 0"
    )
    op.execute(
        "CREATE INDEX idx_agent_attempt_ledger_leased "
        "ON agent_attempt_ledger (refresh_lease_expires_at) "
        "WHERE refresh_lease_expires_at IS NOT NULL"
    )
    op.execute(
        """
        CREATE FUNCTION agent_notify_usage_changed() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM agent_notify_owner(j.user_id, 'usage', j.id)
            FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id
            WHERE a.id = NEW.attempt_id;
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_attempt_ledger_usage_inserted
            AFTER INSERT ON agent_attempt_ledger
            FOR EACH ROW EXECUTE FUNCTION agent_notify_usage_changed()
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_attempt_ledger_usage_changed
            AFTER UPDATE ON agent_attempt_ledger
            FOR EACH ROW
            WHEN (OLD.snapshot IS DISTINCT FROM NEW.snapshot
                  OR OLD.queried_at IS DISTINCT FROM NEW.queried_at
                  OR OLD.last_error_code IS DISTINCT FROM NEW.last_error_code)
            EXECUTE FUNCTION agent_notify_usage_changed()
        """
    )
