"""Stop notifying a job's event streams from inside the transaction that stores the event.

``0030_job_event_notify`` added ``agent_job_events_stored``, a row trigger that
notified ``agent_job_events`` with the job's id for every stored event. Postgres
lets only one transaction that notifies commit at a time: each takes a single
cluster-wide lock at commit and holds it through its WAL flush, so transactions
that notify never share a flush. A streaming turn stores its events several
times a second, and every turn's uploads queued behind that one lock.

The store now wakes the job's streams itself once an upload has committed: the
streams of the process that stored it at once, those of any other process
through one notification per job on the same channel, sent by that process's
listening connection at most once every 25 ms for everything stored meanwhile
(``cloud_agent.workers.change_wakes``). The usage push a model call sends moved
out of the transaction the same way. The trigger on a job's change of state,
``agent_jobs_state_changed``, stays: it fires a few times a turn, from many
writers. So does the conversation's owner trigger, which an upload carrying an
assistant message still fires by moving the conversation's ``updated_at``:
once per message, not once per upload.

Dropping the trigger takes ``agent_job_events``'s ``ACCESS EXCLUSIVE`` lock
just for that: it waits for the reads and appends already running on the table,
and those that arrive meanwhile wait behind it. It waits at most
``lock_timeout`` (five seconds), so a long read that holds the table fails the
migration instead of stalling every upload behind it; the revision's
transaction rolls back with nothing changed, and can be applied again. Nothing
is rewritten. The control plane being replaced keeps serving, and still pushes
usage from its own transactions, but nothing tells its open event streams of a
new event until it is replaced: they read on their 15-second backstop.

The downgrade puts the trigger and its function back as 0030 made them, under
the same bound: creating the trigger waits for the uploads running on the table
and holds back new ones.

Revision ID: 0130_drop_event_notify_trigger
Revises: 0129_work_wake_targets
"""

from __future__ import annotations

from alembic import op

revision = "0130_drop_event_notify_trigger"
down_revision = "0129_work_wake_targets"
branch_labels = None
depends_on = None

#: The longest either direction waits for ``agent_job_events``'s lock. ``LOCAL``:
#: it ends with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Drop the per-event notification trigger and its function."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TRIGGER agent_job_events_stored ON agent_job_events")
    op.execute("DROP FUNCTION agent_notify_job_event_stored()")


def downgrade() -> None:
    """Notify ``agent_job_events`` with the job id on every stored event again, as 0030 did."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        CREATE FUNCTION agent_notify_job_event_stored() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('agent_job_events', NEW.job_id);
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_job_events_stored
            AFTER INSERT ON agent_job_events
            FOR EACH ROW
            EXECUTE FUNCTION agent_notify_job_event_stored()
        """
    )
