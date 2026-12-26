"""Add the slots that sign-ins made before a task hold on their host.

An owner can sign in to an agent's vendor before sending a task, in a sandbox of its own on a
host. ``agent_sign_in_slots`` has one row for each: an id of its own, the host, and when the row
stops counting, which is after the host has removed the sandbox. It names no account. The host's
slot counts add the current rows to its turns and environment runs.

Creating the table locks nothing that exists. The control plane this release replaces neither
writes nor reads it. The downgrade drops it; the sign-ins then under way hold no slot.

Revision ID: 0182_sign_in_slots
Revises: 0181_sign_in_wait
"""

from __future__ import annotations

from alembic import op

revision = "0182_sign_in_slots"
down_revision = "0181_sign_in_wait"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the empty table."""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_sign_in_slots (
            id TEXT PRIMARY KEY,
            host TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL
        )
        """
    )


def downgrade() -> None:
    """Drop the table."""
    op.execute("DROP TABLE IF EXISTS agent_sign_in_slots")
