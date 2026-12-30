"""Keep the companion an owner chose.

``agent_user_profiles.companion`` is empty until the owner picks one, and the account then goes on
with the one its id gives it. The names it may hold are the API's to check, so that a companion
can be added without a revision.

Adding the column changes only the catalog. It takes the table's ``ACCESS EXCLUSIVE`` lock, for
which the revision waits at most ``lock_timeout`` (five seconds) and otherwise fails with nothing
changed. The control plane this release replaces neither writes nor reads it. The downgrade drops
it, and with it every choice.

Revision ID: 0209_chosen_companion
Revises: 0208_context_totals
"""

from __future__ import annotations

from alembic import op

revision = "0209_chosen_companion"
down_revision = "0208_context_totals"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the column, empty for everyone."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_user_profiles ADD COLUMN IF NOT EXISTS companion TEXT")


def downgrade() -> None:
    """Drop it."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_user_profiles DROP COLUMN IF EXISTS companion")
