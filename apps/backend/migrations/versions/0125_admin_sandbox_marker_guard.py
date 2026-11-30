"""Mark a group changed once per transaction, not once per write.

Revision 0097's ``agent_mark_admin_sandbox_change`` upserts a group's row in
``agent_admin_sandbox_changes`` from the trigger of every write to the group.
A host heartbeat writes a running group's row two or three times in one
transaction: its terminal census, its resource sample and its idle deadline.
Each upsert wrote the marker again with the same ``change_xid``, the only
thing a reader takes from it, and each was a new row version and an entry in
each of the marker's three indexes, since ``changed_at`` is indexed too.

The upsert now skips a marker that already names the writing transaction.
What a reader sees is unchanged: the marker names the last transaction that
wrote the group, and a write rolled back to a savepoint takes its marker with
it, so the next write marks the group again. ``changed_at`` keeps the first
write's time within a transaction; only the retention of markers reads it.
Only the function changes. No table is locked, and the control plane being
replaced runs the same statements under the new function.

Revision ID: 0125_admin_sandbox_marker_guard
Revises: 0124_hot_lease_renewals
"""

from __future__ import annotations

from alembic import op

revision = "0125_admin_sandbox_marker_guard"
down_revision = "0124_hot_lease_renewals"
branch_labels = None
depends_on = None

_ONCE_PER_TRANSACTION = """
CREATE OR REPLACE FUNCTION agent_mark_admin_sandbox_change(kind text, entity text)
RETURNS void LANGUAGE SQL AS $$
    INSERT INTO agent_admin_sandbox_changes (kind,entity_id,change_xid)
    VALUES (kind,entity,pg_current_xact_id())
    ON CONFLICT (kind,entity_id) DO UPDATE SET
        -- A transaction with a smaller XID may write this entity later.
        -- Store the last writer, not the numerically greatest XID.
        change_xid=EXCLUDED.change_xid,
        changed_at=clock_timestamp()
    -- A marker this transaction already wrote says all a second one would.
    WHERE agent_admin_sandbox_changes.change_xid IS DISTINCT FROM EXCLUDED.change_xid
$$
"""

_EVERY_WRITE = """
CREATE OR REPLACE FUNCTION agent_mark_admin_sandbox_change(kind text, entity text)
RETURNS void LANGUAGE SQL AS $$
    INSERT INTO agent_admin_sandbox_changes (kind,entity_id,change_xid)
    VALUES (kind,entity,pg_current_xact_id())
    ON CONFLICT (kind,entity_id) DO UPDATE SET
        -- A transaction with a smaller XID may write this entity later.
        -- Store the last writer, not the numerically greatest XID.
        change_xid=EXCLUDED.change_xid,
        changed_at=clock_timestamp()
$$
"""


def upgrade() -> None:
    """Skip a marker that already names the writing transaction."""
    op.execute(_ONCE_PER_TRANSACTION)


def downgrade() -> None:
    """Restore revision 0097's function, which writes the marker on every write."""
    op.execute(_EVERY_WRITE)
