"""Drop the wake-ups sent to background workers that no longer exist.

``0032_push_usage_and_workers`` woke the control plane's snapshot, publish and
ledger workers on the ``agent_background_work`` channel. The snapshot and
publish workers went with the platform publisher (#1103) and the ledger
refresher with the Gateway's grants, and nothing has listened on the channel
since. Its triggers still fired on every finished job, attempt and turn:

- ``agent_jobs_snapshot_due``, when a job reaches a terminal state;
- ``agent_attempts_ledger_due``, when an attempt stops running;
- ``agent_thread_sandbox_memberships_quiet``, when a member's turn ends;
- ``agent_sandboxes_snapshot_due`` and ``agent_sandboxes_import_due``, on a
  sandbox group's operation count and snapshot state;
- ``agent_attempt_ledger_refresh_scheduled``, on a ledger row's next refresh.

This drops them and their functions, ``agent_wake_background_from_trigger``
and ``agent_notify_background``. The channels the control plane does listen
on (``agent_work_available``, ``agent_job_events``, ``agent_owner_changes``,
``agent_mcp_decisions``) are untouched. No row changes.

Each ``DROP TRIGGER``, and each ``CREATE TRIGGER`` of the downgrade, takes its
hot table's exclusive lock. It is waited for at most ``lock_timeout`` (five
seconds): a long read on one of them fails the revision, whose transaction
rolls back with nothing changed and can be applied again, instead of
stalling every claim and settle behind it.

The downgrade puts the functions and triggers back as ``0032`` made them.

Revision ID: 0133_drop_background_wakeups
Revises: 0132_drop_orphan_tables
"""

from __future__ import annotations

from alembic import op

revision = "0133_drop_background_wakeups"
down_revision = "0132_drop_orphan_tables"
branch_labels = None
depends_on = None


#: The longest either direction waits for a table's lock. ``LOCAL``: it ends
#: with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_TRIGGERS = (
    ("agent_jobs_snapshot_due", "agent_jobs"),
    ("agent_attempts_ledger_due", "agent_attempts"),
    ("agent_thread_sandbox_memberships_quiet", "agent_thread_sandbox_memberships"),
    ("agent_sandboxes_snapshot_due", "agent_sandboxes"),
    ("agent_sandboxes_import_due", "agent_sandboxes"),
    ("agent_attempt_ledger_refresh_scheduled", "agent_attempt_ledger"),
)


def upgrade() -> None:
    """Drop the triggers, then the functions they called."""
    op.execute(_LOCK_TIMEOUT_SQL)
    for trigger, table in _TRIGGERS:
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
    op.execute("DROP FUNCTION agent_wake_background_from_trigger()")
    op.execute("DROP FUNCTION agent_notify_background(TEXT)")


def downgrade() -> None:
    """Put the functions and the triggers back."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        CREATE FUNCTION agent_notify_background(kind TEXT) RETURNS void
        LANGUAGE sql AS $$ SELECT pg_notify('agent_background_work', kind) $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION agent_wake_background_from_trigger() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM agent_notify_background(TG_ARGV[0]);
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_sandboxes_snapshot_due
            AFTER UPDATE ON agent_sandboxes
            FOR EACH ROW
            WHEN ((NEW.snapshot_state = 'pending'
                   AND OLD.snapshot_state IS DISTINCT FROM 'pending'
                   AND OLD.snapshot_state IS DISTINCT FROM 'snapshotting')
                  OR (NEW.active_operation_count = 0 AND OLD.active_operation_count <> 0)
                  OR (NEW.snapshot_state = 'pending'
                      AND NEW.state IN ('running', 'stopped')
                      AND OLD.state IS DISTINCT FROM NEW.state))
            EXECUTE FUNCTION agent_wake_background_from_trigger('snapshot')
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_sandboxes_import_due
            AFTER UPDATE ON agent_sandboxes
            FOR EACH ROW
            WHEN (NEW.snapshot_state = 'importing'
                  AND OLD.snapshot_state IS DISTINCT FROM 'importing')
            EXECUTE FUNCTION agent_wake_background_from_trigger('publish')
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_thread_sandbox_memberships_quiet
            AFTER UPDATE OF active_attempt_id ON agent_thread_sandbox_memberships
            FOR EACH ROW
            WHEN (OLD.active_attempt_id IS NOT NULL AND NEW.active_attempt_id IS NULL)
            EXECUTE FUNCTION agent_wake_background_from_trigger('snapshot')
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_jobs_snapshot_due
            AFTER UPDATE OF state ON agent_jobs
            FOR EACH ROW
            WHEN (OLD.state IS DISTINCT FROM NEW.state
                  AND NEW.state IN ('succeeded', 'failed', 'cancelled'))
            EXECUTE FUNCTION agent_wake_background_from_trigger('snapshot')
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_attempts_ledger_due
            AFTER UPDATE OF status ON agent_attempts
            FOR EACH ROW
            WHEN (OLD.status = 'running' AND NEW.status <> 'running')
            EXECUTE FUNCTION agent_wake_background_from_trigger('ledger')
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_attempt_ledger_refresh_scheduled
            AFTER UPDATE OF next_refresh_at ON agent_attempt_ledger
            FOR EACH ROW
            WHEN (NEW.next_refresh_at IS NOT NULL
                  AND NEW.next_refresh_at IS DISTINCT FROM OLD.next_refresh_at)
            EXECUTE FUNCTION agent_wake_background_from_trigger('ledger')
        """
    )
