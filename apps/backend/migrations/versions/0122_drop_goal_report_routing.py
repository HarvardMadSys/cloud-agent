"""Stop routing goal rounds by ``goal_report_v1``.

An automatic goal round stored ``goal_report_v1`` in its ``metadata.requires``,
and the claim hands a turn only to a host that advertises everything it
requires. Every shared-live host reports a turn's final message whole, so the
capability told this release's hosts from an earlier release's, which no
longer exist. Hosts stop advertising it and the control plane stops writing it.

A turn copies its parent's metadata, so the requirement also travels into every
later turn of a conversation that once had a goal round. Left stored, it would
keep each queued one, and each follow-up created from one, waiting for a host
that never comes. This revision removes ``goal_report_v1`` from every turn's
``metadata.requires``, and removes ``requires`` where nothing else is left in it.
Nothing else in the metadata changes.

Rows of ``agent_jobs`` that name it are rewritten once. The downgrade changes
nothing: a turn without the requirement can run on any host, as before.

Revision ID: 0122_drop_goal_report_routing
Revises: 0121_drop_mcp_revocation
"""

from __future__ import annotations

from alembic import op

revision = "0122_drop_goal_report_routing"
down_revision = "0121_drop_mcp_revocation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Remove the requirement from every turn that names it."""
    op.execute(
        """
        UPDATE agent_jobs
        SET metadata = CASE
            WHEN (metadata->'requires') - 'goal_report_v1' = '[]'::jsonb
                THEN metadata - 'requires'
            ELSE jsonb_set(metadata, '{requires}', (metadata->'requires') - 'goal_report_v1')
        END
        WHERE jsonb_typeof(metadata->'requires') = 'array'
          AND (metadata->'requires') ? 'goal_report_v1'
        """
    )


def downgrade() -> None:
    """Leave every turn as it is: one without the requirement runs on any host."""
