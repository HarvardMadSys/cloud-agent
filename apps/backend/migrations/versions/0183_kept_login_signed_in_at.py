"""Record when an owner last signed in to an agent, or forgot the sign-in.

``agent_subscription_logins.updated_at`` moves with every refresh a chat gives. A chat whose new
sign-in did not reach the control plane gives it again later, and only the time of the last sign-in
or Forget (``signed_in_at``) says which of the two came last. Rows that exist take ``updated_at``,
the nearest time known for them.

The downgrade drops the column.

Revision ID: 0183_kept_login_signed_in_at
Revises: 0182_sign_in_slots
"""

from __future__ import annotations

from alembic import op

revision = "0183_kept_login_signed_in_at"
down_revision = "0182_sign_in_slots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the time of the last sign-in or Forget."""
    op.execute(
        "ALTER TABLE agent_subscription_logins "
        "ADD COLUMN signed_in_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"
    )
    op.execute("UPDATE agent_subscription_logins SET signed_in_at = updated_at")


def downgrade() -> None:
    """Drop the time of the last sign-in or Forget."""
    op.execute("ALTER TABLE agent_subscription_logins DROP COLUMN signed_in_at")
