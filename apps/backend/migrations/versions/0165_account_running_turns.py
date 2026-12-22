"""Let an administrator give one account its own cap on running turns.

The setting ``turns.max_running_per_user`` caps every owner's running turns
alike. ``agent_local_accounts.max_running_turns`` replaces it for one account:

- ``NULL``: the account has no cap of its own, and the setting applies;
- ``0``: the account has no limit, whatever the setting says;
- a positive number: that many turns.

``NULL`` and ``0`` stay apart so that an account exempted from the setting is
not put back under it, and the reverse. Every existing account starts at
``NULL``, so nothing changes until an administrator sets one. The ``CHECK``
refuses a negative number, which no reader could apply. Erasing an account
clears the column. No index: a claim reads the account by its id, and the one
other reader asks every few seconds whether any row holds a value, over a table
with a row per account.

Adding the column changes only the catalog; validating the ``CHECK`` reads the
table once while holding its ``ACCESS EXCLUSIVE`` lock. Every request that
reads an account takes that table, so the revision waits at most
``lock_timeout`` (five seconds) for the lock: a long transaction fails the
migration, which rolls back with nothing changed and can be applied again. The
control plane this release replaces neither writes nor reads the column, and
serves on this revision until its replacement does, applying the setting alone.

The downgrade drops the column and every exception with it: the setting applies
to every account again. It stops no turn.

Revision ID: 0165_account_running_turns
Revises: 0164_running_turns_index
"""

from __future__ import annotations

from alembic import op

revision = "0165_account_running_turns"
down_revision = "0164_running_turns_index"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add an account's own cap on running turns."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_local_accounts
            ADD COLUMN IF NOT EXISTS max_running_turns INTEGER,
            DROP CONSTRAINT IF EXISTS agent_local_accounts_max_running_turns_check,
            ADD CONSTRAINT agent_local_accounts_max_running_turns_check
                CHECK (max_running_turns >= 0)
        """
    )


def downgrade() -> None:
    """Drop every account's own cap; the setting applies to all of them again."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_local_accounts
            DROP COLUMN IF EXISTS max_running_turns
        """
    )
