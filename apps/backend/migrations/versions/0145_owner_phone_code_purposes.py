"""Accept the two phone-code purposes that confirm removing a way into an account.

An owner now confirms unlinking the sign-in provider and removing the
account's phone number as any other change of how the account signs in: with
the password, or for an account without one a code sent to its own number.
Each such code is bound to what it confirms, so these two need purposes of
their own, ``unlink_provider`` and ``remove_phone``; the purpose ``CHECK`` of
``agent_local_phone_codes`` accepts them beside the others.

Replacing the ``CHECK`` takes the table's ``ACCESS EXCLUSIVE`` lock and reads
the table once to validate it. The table holds only codes asked for in the last
day, but every code request writes it, so the revision waits at most
``lock_timeout`` (five seconds) for the lock: a long transaction fails the
migration, which rolls back with nothing changed and can be applied again.
The control plane this release replaces asks for neither purpose, so it serves
on this revision until its replacement does.

The downgrade deletes any codes of the two purposes, which only this release
asks for and which expire within minutes, and accepts the earlier purposes
alone.

Revision ID: 0145_owner_phone_code_purposes
Revises: 0144_model_account_handles
"""

from __future__ import annotations

from alembic import op

revision = "0145_owner_phone_code_purposes"
down_revision = "0144_model_account_handles"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"
_EARLIER = (
    "'signup', 'login', 'bind', 'delete_account', 'bind_email', 'set_password', 'link_provider'"
)


def _replace_purpose_check(purposes: str) -> None:
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        f"""
        ALTER TABLE agent_local_phone_codes
            DROP CONSTRAINT agent_local_phone_codes_purpose_check,
            ADD CONSTRAINT agent_local_phone_codes_purpose_check CHECK (purpose IN ({purposes}))
        """
    )


def upgrade() -> None:
    """Accept codes that confirm unlinking the provider and removing the phone number."""
    _replace_purpose_check(f"{_EARLIER}, 'unlink_provider', 'remove_phone'")


def downgrade() -> None:
    """Drop the codes of the two purposes and accept the earlier purposes alone."""
    op.execute(
        "DELETE FROM agent_local_phone_codes WHERE purpose IN ('unlink_provider', 'remove_phone')"
    )
    _replace_purpose_check(_EARLIER)
