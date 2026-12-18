"""Count each account's wrong verification codes for its lifetime, and stop at a cap.

A verification mail's six-digit code allows five checks, and an account ten a
day, but a resend supersedes the code and the daily window reopens, so whoever
signed up first with another person's address could keep guessing, ten a day,
for as long as the account lasts. Proving an address on an allowed domain
approves the account, and proving a listed administrator address makes it an
administrator, so slow guessing was worth it. The link carries 256 random bits
and cannot be guessed.

``agent_local_accounts.email_code_failures`` counts the account's code checks
that compared a code and did not match, whichever mail the code came from. It
lives on the account row, not on the links' rows of
``agent_local_auth_tokens``, because expired links are swept a day after they
expire and would take the count with them. Once it reaches the cap
(``EMAIL_CODE_MAX_FAILURES`` in ``cloud_agent.accounts.config``) the code route
refuses every code for the account, and only following a link proves its
address. Existing accounts start at zero.

Adding the column with a constant default changes only the catalog; validating
the new ``CHECK`` reads the table once while holding its ``ACCESS EXCLUSIVE``
lock. Every request that reads an account takes that table, so the revision
waits at most ``lock_timeout`` (five seconds) for the lock: a long transaction
fails the migration, which rolls back with nothing changed and can be applied
again. The control plane this release replaces neither writes nor reads the
column, and serves on this revision until its replacement does.

The downgrade drops the column, and with it the count: every account may guess
again, within the per-code and daily limits.

Revision ID: 0155_email_code_failures
Revises: 0154_conversation_activity
"""

from __future__ import annotations

from alembic import op

revision = "0155_email_code_failures"
down_revision = "0154_conversation_activity"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the count of an account's wrong verification codes."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_local_accounts
            ADD COLUMN IF NOT EXISTS email_code_failures INTEGER NOT NULL DEFAULT 0,
            DROP CONSTRAINT IF EXISTS agent_local_accounts_email_code_failures_check,
            ADD CONSTRAINT agent_local_accounts_email_code_failures_check
                CHECK (email_code_failures >= 0)
        """
    )


def downgrade() -> None:
    """Drop the count; codes are limited per code and per day again."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_local_accounts
            DROP COLUMN IF EXISTS email_code_failures
        """
    )
