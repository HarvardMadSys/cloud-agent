"""Give each verification link a six-digit code that proves the mailbox as the link does.

A verification mail now carries a code beside its link, so whoever signed up on
one device can read the mail on another and type the code where they signed up
(``POST /v1/auth/verify-email/code``). The code is kept on its link's own row of
``agent_local_auth_tokens``, as ``code_hash``, a keyed hash: it expires, is
superseded and is spent with the link, and ``code_attempts`` counts every check
of it, right or wrong, which stops at five. Only a verification link has one.

Adding both columns changes only the catalog; validating the new ``CHECK``
reads the table once while holding its ``ACCESS EXCLUSIVE`` lock. The table
holds only links mailed in the last day or two, but every sign-up and every
followed link writes it, so the revision waits at most ``lock_timeout`` (five
seconds) for the lock: a long transaction fails the migration, which rolls back
with nothing changed and can be applied again. The control plane this release
replaces neither writes nor reads either column, and its links still work, so
it serves on this revision until its replacement does.

The downgrade drops both columns: a code already mailed stops working, and its
link keeps working.

Revision ID: 0149_email_verification_codes
Revises: 0148_sandbox_manager_producer
"""

from __future__ import annotations

from alembic import op

revision = "0149_email_verification_codes"
down_revision = "0148_sandbox_manager_producer"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the code of a verification link and the count of its checks."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_local_auth_tokens
            ADD COLUMN code_hash BYTEA,
            ADD COLUMN code_attempts INTEGER NOT NULL DEFAULT 0,
            ADD CONSTRAINT agent_local_auth_tokens_code_check CHECK (
                code_hash IS NULL OR (length(code_hash) = 32 AND purpose = 'verify_email')
            ),
            ADD CONSTRAINT agent_local_auth_tokens_code_attempts_check CHECK (code_attempts >= 0)
        """
    )


def downgrade() -> None:
    """Drop both columns; the links keep working."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_local_auth_tokens
            DROP COLUMN code_attempts,
            DROP COLUMN code_hash
        """
    )
