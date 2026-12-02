"""Drop the attempt's Gateway grant and the attempt ledger's usage hints.

A residency once carried a Gateway grant, and the schema kept track of it:
the attempt's own (``agent_attempts.grant_id``), the membership's
``residency_grant_id`` and ``residency_binding_id`` (``0004`` moved them
there), the grants a Fork's rotation replaced
(``agent_session_forks.previous_source_grant_id`` and
``previous_target_grant_id``), and ``agent_attempt_ledger``, which copied each
admitted attempt's grant so a worker could read its usage from the Gateway.
The grants went with the Gateway (AGENTS.md §5). Every residency minted since
sets the membership's two columns to NULL, and the ledger copies only a grant
that is set, so nothing has been written to it. This release reads none of
them and writes only the NULLs a mint gives the membership's two; the Usage
pages read what the agents report, and the control plane sends the owner's
``usage`` hint itself.

This drops what the control plane being replaced does not touch either:
``agent_attempts.grant_id`` with its index, and the ledger's two ``usage``
triggers with their function ``agent_notify_usage_changed``, which nothing can
fire (the ledger's refresh wake-up went in ``0133``). Whatever an earlier
release left in the column is lost; nothing reads it. The ledger and the
membership's and the Fork's grant columns stay: that control plane still
writes them when it opens a residency, renews one on a host's heartbeat,
admits a turn or prepares a Fork, so dropping them now would fail those until
its replacement serves. A later revision drops them.

Each drop changes only the catalog, under its table's ``ACCESS EXCLUSIVE``
lock. Attempts are written on every lease renewal, so the revision waits at
most ``lock_timeout`` (five seconds) for each lock: a long transaction holding
one fails the migration, which rolls back with nothing changed and can be
applied again, instead of stalling every renewal behind it.

The downgrade puts the column, its index, the function and the triggers back;
the column is empty.

Revision ID: 0135_drop_attempt_grant
Revises: 0134_finish_late_settings_import
"""

from __future__ import annotations

from alembic import op

revision = "0135_drop_attempt_grant"
down_revision = "0134_finish_late_settings_import"
branch_labels = None
depends_on = None

#: The longest either direction waits for a table's lock. ``LOCAL``: it ends
#: with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Drop the ledger's usage triggers and their function, then the attempt's grant."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TRIGGER agent_attempt_ledger_usage_inserted ON agent_attempt_ledger")
    op.execute("DROP TRIGGER agent_attempt_ledger_usage_changed ON agent_attempt_ledger")
    op.execute("DROP FUNCTION agent_notify_usage_changed()")
    op.execute("DROP INDEX idx_agent_attempts_grant")
    op.execute("ALTER TABLE agent_attempts DROP COLUMN grant_id")


def downgrade() -> None:
    """Put the attempt's grant column, its index and the ledger's usage triggers back."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_attempts ADD COLUMN grant_id TEXT")
    op.execute(
        "CREATE INDEX idx_agent_attempts_grant ON agent_attempts (grant_id) "
        "WHERE grant_id IS NOT NULL"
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
