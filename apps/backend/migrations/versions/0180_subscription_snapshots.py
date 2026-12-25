"""Passive subscription account identity and rate-limit quota snapshots.

Stores only non-secret display metadata parsed locally from a kept sign-in file
(``account_label``, ``plan_tier``) and passive quota window snapshots emitted
natively by unmodified official CLIs during normal turns (``windows_json``).
No credentials or tokens are ever stored in this table, and no vendor API calls
are made by the control plane.

One row per owner and agent, deleted when the owner forgets that agent's kept
sign-in, reclaims an unproven account, or erases the account.

One new table and nothing else. The control plane being replaced never reads
or writes it. The downgrade drops it cleanly.

Revision ID: 0180_subscription_snapshots
Revises: 0179_delete_model_key_copies
"""

from __future__ import annotations

from alembic import op

revision = "0180_subscription_snapshots"
down_revision = "0179_delete_model_key_copies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the table of non-secret subscription account and quota snapshots."""
    op.execute(
        """
        CREATE TABLE agent_subscription_snapshots (
            user_id TEXT NOT NULL,
            runtime TEXT NOT NULL CHECK (runtime ~ '^[a-z][a-z0-9-]{0,31}$'),
            account_label TEXT,
            plan_tier TEXT,
            windows_json JSONB NOT NULL DEFAULT '[]'::jsonb
                CHECK (jsonb_typeof(windows_json) = 'array'),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (user_id, runtime)
        )
        """
    )


def downgrade() -> None:
    """Drop every subscription snapshot."""
    op.execute("DROP TABLE agent_subscription_snapshots")
