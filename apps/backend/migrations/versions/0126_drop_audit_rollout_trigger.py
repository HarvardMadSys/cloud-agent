"""Drop the admin audit trail's rollout trigger, and require the attribution it filled.

``0114_admin_audit_attribution`` added ``agent_admin_audit_attribute_legacy``,
a ``BEFORE INSERT`` trigger on ``agent_admin_audit_log`` that filled a row's
target, outcome and names when the release before it, still running during
that rollout, wrote only the columns it knew. Every writer since fills them
itself (``cloud_agent.storage._sql.admin_audit.insert_audit_row``), so the
trigger returns at its first check for every row written now. 0114 said the
next revision would drop it; none did, and this one does.

A row is left without attribution only where that trigger failed, which it
reported as a warning and let the row through. Such a row gets what 0114 gave
a row of an undeclared action: the target ``unknown`` (or the affected user),
and an outcome from ``success`` and a recorded ``refused`` or ``replayed``.
Then ``target_type``, ``target_id`` and ``outcome`` become ``NOT NULL``, so
the Audit log reads them as stored, with no fallback.

The update touches only such rows, normally none. Setting the three columns
``NOT NULL`` holds the table's ``ACCESS EXCLUSIVE`` lock while it reads every
row once to check them. The control plane being replaced writes all three on
every row, so it keeps recording actions throughout.

The downgrade makes the columns nullable again and puts the trigger back as
0114 made it, with 0114's own builder, so the schema is 0125's again: a
database taken back to 0125 or earlier upgrades through this revision once
more. Every release since 0114 attributes its own rows, so the trigger leaves
them alone again.

Revision ID: 0126_drop_audit_rollout_trigger
Revises: 0125_admin_sandbox_marker_guard
"""

from __future__ import annotations

from alembic import context, op

revision = "0126_drop_audit_rollout_trigger"
down_revision = "0125_admin_sandbox_marker_guard"
branch_labels = None
depends_on = None

_COLUMNS = ("target_type", "target_id", "outcome")
#: The revision that made the trigger, whose builder the downgrade runs again.
_TRIGGER_REVISION = "0114_admin_audit_attribution"


def upgrade() -> None:
    """Drop the trigger and its function, attribute what it left, and require it."""
    op.execute("DROP TRIGGER agent_admin_audit_attribute_legacy ON agent_admin_audit_log")
    op.execute("DROP FUNCTION agent_admin_audit_attribute_legacy()")
    op.execute(
        """
        UPDATE agent_admin_audit_log
        SET target_type = COALESCE(target_type, 'unknown'),
            target_id = COALESCE(target_id, target_user_id, 'unknown'),
            outcome = COALESCE(outcome, CASE
                WHEN details->>'outcome' IN ('refused', 'replayed') THEN details->>'outcome'
                WHEN NOT success THEN 'failed'
                ELSE 'applied'
            END)
        WHERE target_type IS NULL OR target_id IS NULL OR outcome IS NULL
        """
    )
    op.execute(
        "ALTER TABLE agent_admin_audit_log "
        + ", ".join(f"ALTER COLUMN {column} SET NOT NULL" for column in _COLUMNS)
    )


def downgrade() -> None:
    """Make the three columns nullable again and put the trigger back as 0114 made it."""
    op.execute(
        "ALTER TABLE agent_admin_audit_log "
        + ", ".join(f"ALTER COLUMN {column} DROP NOT NULL" for column in _COLUMNS)
    )
    # 0114's own builder, rather than a copy: the function comes back with the
    # action table 0114 froze, and the upgrade finds what it drops.
    context.script.get_revision(_TRIGGER_REVISION).module._add_rollout_trigger()
