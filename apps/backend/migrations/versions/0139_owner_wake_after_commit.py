"""Leave a conversation's owner notification to the upload that moved it, after its commit.

``0128_drop_event_notify_trigger`` took a turn's event uploads out of
Postgres's notify lock, but an upload carrying an assistant message still took
it: the message moves its conversation's ``updated_at``, and the conversation's
owner trigger (``agent_threads_owner_changed``, calling
``agent_notify_owner_change`` as ``0101_notification_state_deltas`` made it)
notified ``agent_owner_changes`` from inside the upload's transaction. A
transaction that notifies takes that one cluster-wide lock at commit and holds
it through its WAL flush, so these commits could not share a flush.

The function now skips its notification for the one row a writer names in the
transaction-local setting ``cloud_agent.owner_wake_after_commit`` as
``<kind>:<id>``. The upload names its conversation in the statement that moves
it, and once it has committed wakes that owner itself, through the same
post-commit path as its job's events (``cloud_agent.ports.change_wakes``): at
once in its own process, within 25 ms in any other. Every other writer of
jobs and conversations names nothing, and is notified exactly as before.
What the function records in ``agent_notification_changes`` is unchanged.

Only the function changes: no table is locked and no row is written. The
control plane being replaced never names a row, so it keeps serving and its
notifications are unchanged. The lock timeout bounds the wait anyway.

The downgrade restores the function as ``0101`` made it.

Revision ID: 0139_owner_wake_after_commit
Revises: 0138_settle_older_release_rows
"""

from __future__ import annotations

from alembic import context, op

revision = "0139_owner_wake_after_commit"
down_revision = "0138_settle_older_release_rows"
branch_labels = None
depends_on = None

#: The revision whose function the downgrade restores, from its own text.
_FUNCTION_REVISION = "0101_notification_state_deltas"

#: ``LOCAL``: it ends with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_NOTIFY_FUNCTION = """
CREATE OR REPLACE FUNCTION agent_notify_owner_change() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    changed RECORD;
    durable BOOLEAN := TRUE;
    terminal_job BOOLEAN := FALSE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        changed := OLD;
    ELSE
        changed := NEW;
    END IF;
    IF TG_OP = 'INSERT' AND TG_ARGV[0] = 'job' THEN
        durable := NEW.fork_source_job_id IS NULL;
    ELSIF TG_OP = 'DELETE' AND TG_ARGV[0] = 'job' THEN
        durable := OLD.fork_source_job_id IS NULL;
    ELSIF TG_OP = 'UPDATE' AND TG_ARGV[0] = 'thread' THEN
        durable := OLD.user_id IS DISTINCT FROM NEW.user_id
            OR OLD.title IS DISTINCT FROM NEW.title
            OR OLD.repo IS DISTINCT FROM NEW.repo
            OR OLD.deleted_at IS DISTINCT FROM NEW.deleted_at;
    ELSIF TG_OP = 'UPDATE' AND TG_ARGV[0] = 'job' THEN
        durable := OLD.fork_source_job_id IS DISTINCT FROM NEW.fork_source_job_id
            OR (NEW.fork_source_job_id IS NULL AND (
                OLD.user_id IS DISTINCT FROM NEW.user_id
                OR OLD.thread_id IS DISTINCT FROM NEW.thread_id
                OR OLD.state IS DISTINCT FROM NEW.state
                OR OLD.current_attempt_id IS DISTINCT FROM NEW.current_attempt_id
                OR OLD.cancel_requested IS DISTINCT FROM NEW.cancel_requested
            ));
    END IF;
    IF TG_ARGV[0] = 'job' THEN
        IF TG_OP <> 'DELETE' THEN
            terminal_job := NEW.fork_source_job_id IS NULL
                AND NEW.state IN ('succeeded','failed','cancelled');
        END IF;
    END IF;
    IF durable THEN
        INSERT INTO agent_notification_changes (
            kind,entity_id,user_id,change_xid,changed_at,terminal
        ) VALUES (
            TG_ARGV[0],changed.id,changed.user_id,pg_current_xact_id(),
            clock_timestamp(),terminal_job
        )
        ON CONFLICT (kind,entity_id) DO UPDATE SET
            user_id=EXCLUDED.user_id,
            change_xid=EXCLUDED.change_xid,
            changed_at=EXCLUDED.changed_at,
            terminal=EXCLUDED.terminal;
    END IF;
    -- A writer that wakes this row's owner itself, after its commit, names it
    -- here: its transaction then commits without the notify lock.
    IF current_setting('cloud_agent.owner_wake_after_commit', true)
            IS DISTINCT FROM TG_ARGV[0] || ':' || changed.id THEN
        PERFORM pg_notify(
            'agent_owner_changes',
            json_build_object(
                'user', changed.user_id, 'kind', TG_ARGV[0], 'id', changed.id
            )::text
        );
    END IF;
    RETURN NULL;
END;
$$
"""


def upgrade() -> None:
    """Skip the notification for the row the writing transaction wakes itself."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_NOTIFY_FUNCTION)


def downgrade() -> None:
    """Notify for every row again, with 0101's own function."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(context.script.get_revision(_FUNCTION_REVISION).module._NOTIFY_FUNCTION)
