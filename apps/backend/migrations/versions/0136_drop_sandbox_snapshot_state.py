"""Drop ``agent_sandboxes.snapshot_state``, which nothing has moved since the publisher.

The platform publisher captured a sandbox group's workspace into snapshots and
moved ``snapshot_state`` through ``pending``, ``snapshotting`` and
``importing`` while it did. The publisher went in #1103, its snapshot tables in
``0132`` and the wake-ups that watched the column in ``0133``. Nothing writes
the column any more, so a group created since stays ``quiescent``, and one an
earlier release left mid-capture stays there for good. The Admin sandbox views
were the last readers.

This drops the column with its check. The lifecycle trigger
``trg_agent_sandbox_lifecycle_event`` watched it too: its function
``agent_record_sandbox_lifecycle_event`` no longer records a
``snapshot_state_changed`` event or a ``snapshot_state`` in a new group's
``created`` event, and the trigger no longer fires on the column. Events
already recorded are kept as they are. A control plane from before this
revision reads the column in the Admin sandbox views and in its database
browser's ``agent_sandboxes``: while one still serves, those fail.

The trigger and the column change only the catalog, under
``agent_sandboxes``'s ``ACCESS EXCLUSIVE`` lock, which the revision waits at
most ``lock_timeout`` (five seconds) for: a long transaction holding the
table fails the migration, which rolls back and can be applied again.

The downgrade puts the column back, every group ``quiescent``, with the 0046
function and trigger.

Revision ID: 0136_drop_sandbox_snapshot_state
Revises: 0135_drop_attempt_grant
"""

from __future__ import annotations

from alembic import op

revision = "0136_drop_sandbox_snapshot_state"
down_revision = "0135_drop_attempt_grant"
branch_labels = None
depends_on = None

#: The longest either direction waits for ``agent_sandboxes``'s lock. ``LOCAL``:
#: it ends with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

#: The lifecycle recorder's events for every transition but the snapshot's.
_TRANSITIONS = """
            IF OLD.state IS DISTINCT FROM NEW.state THEN
                INSERT INTO agent_sandbox_events (
                    sandbox_id, generation, event_type, from_state, to_state, source
                ) VALUES (
                    NEW.id, NEW.generation, 'state_changed', OLD.state, NEW.state, 'system'
                );
            END IF;{snapshot}
            IF OLD.container_id IS DISTINCT FROM NEW.container_id THEN
                INSERT INTO agent_sandbox_events (
                    sandbox_id, generation, event_type, source, details
                ) VALUES (
                    NEW.id, NEW.generation, 'container_changed', 'system',
                    jsonb_build_object(
                        'previous_present', OLD.container_id IS NOT NULL,
                        'current_present', NEW.container_id IS NOT NULL
                    )
                );
            END IF;
            IF OLD.archived_at IS DISTINCT FROM NEW.archived_at THEN
                INSERT INTO agent_sandbox_events (
                    sandbox_id, generation, event_type, from_state, to_state, source
                ) VALUES (
                    NEW.id,
                    NEW.generation,
                    'inventory_visibility_changed',
                    CASE WHEN OLD.archived_at IS NULL THEN 'visible' ELSE 'archived' END,
                    CASE WHEN NEW.archived_at IS NULL THEN 'visible' ELSE 'archived' END,
                    'system'
                );
            END IF;
            IF OLD.deletion_state IS DISTINCT FROM NEW.deletion_state THEN
                INSERT INTO agent_sandbox_events (
                    sandbox_id, generation, event_type, from_state, to_state, source
                ) VALUES (
                    NEW.id,
                    NEW.generation,
                    'deletion_state_changed',
                    OLD.deletion_state,
                    NEW.deletion_state,
                    'system'
                );
            END IF;
            RETURN NEW;
"""

_SNAPSHOT_TRANSITION = """
            IF OLD.snapshot_state IS DISTINCT FROM NEW.snapshot_state THEN
                INSERT INTO agent_sandbox_events (
                    sandbox_id, generation, event_type, from_state, to_state, source
                ) VALUES (
                    NEW.id, NEW.generation, 'snapshot_state_changed',
                    OLD.snapshot_state, NEW.snapshot_state, 'system'
                );
            END IF;"""


def _recorder(*, created_details: str, snapshot: str) -> str:
    """``agent_record_sandbox_lifecycle_event`` with these created details."""
    return f"""
        CREATE OR REPLACE FUNCTION agent_record_sandbox_lifecycle_event()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                INSERT INTO agent_sandbox_events (
                    sandbox_id, generation, event_type, to_state, source, details, created_at
                ) VALUES (
                    NEW.id, NEW.generation, 'created', NEW.state, 'system',
                    jsonb_build_object({created_details}
                        'container_present', NEW.container_id IS NOT NULL,
                        'inventory_archived', NEW.archived_at IS NOT NULL,
                        'deletion_state', NEW.deletion_state
                    ),
                    NEW.created_at
                );
                RETURN NEW;
            END IF;
{_TRANSITIONS.format(snapshot=snapshot)}        END;
        $$
        """


def _trigger(columns: str) -> str:
    return f"""
        CREATE TRIGGER trg_agent_sandbox_lifecycle_event
        AFTER INSERT OR UPDATE OF {columns}
        ON agent_sandboxes
        FOR EACH ROW EXECUTE FUNCTION agent_record_sandbox_lifecycle_event()
        """


def upgrade() -> None:
    """Stop recording the snapshot state, then drop the column."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TRIGGER trg_agent_sandbox_lifecycle_event ON agent_sandboxes")
    op.execute(_recorder(created_details="", snapshot=""))
    op.execute(_trigger("state, container_id, archived_at, deletion_state"))
    op.execute("ALTER TABLE agent_sandboxes DROP COLUMN snapshot_state")


def downgrade() -> None:
    """Put the column back, every group quiescent, with 0046's recorder."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_sandboxes ADD COLUMN snapshot_state TEXT NOT NULL DEFAULT 'quiescent'
            CONSTRAINT agent_sandboxes_snapshot_state_check
            CHECK (snapshot_state IN ('quiescent', 'pending', 'snapshotting', 'importing', 'dirty'))
        """
    )
    op.execute("DROP TRIGGER trg_agent_sandbox_lifecycle_event ON agent_sandboxes")
    op.execute(
        _recorder(
            created_details="\n                        'snapshot_state', NEW.snapshot_state,",
            snapshot=_SNAPSHOT_TRANSITION,
        )
    )
    op.execute(_trigger("state, snapshot_state, container_id, archived_at, deletion_state"))
