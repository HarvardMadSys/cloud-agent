"""Keep which provider account an owner's handle stands for.

``agent_model_account_handles.identity_key`` is the account at the model provider that the handle's
keys are on, as a sign-in identity of kind ``provider`` names it (``<issuer> <subject>``). It is
kept where that provider also signs people in, and compared with the account the owner linked:
models are set up only on that one. ``connection_id`` is the connection the last setup saved, whose
key a newly linked account replaces.

``agent_local_login_identities.owner_proven`` is false for a link a model setup made, until the
owner signs in with that account: nobody can sign in to it before they opened it there, so it is
not yet a way in that another may be given up for. Every link before this revision was made by
signing in.

The first two are empty for a handle made before this revision, and stay so until its owner's next setup or
link. Adding the columns changes only the catalog. It takes each table's ``ACCESS EXCLUSIVE``
lock, for which the revision waits at most ``lock_timeout`` (five seconds) and otherwise fails with
nothing changed. The control plane this release replaces neither writes nor reads them. The
downgrade drops them: an owner with a linked account then sets up on the account the handle stands
for, whichever that is.

Revision ID: 0200_linked_model_accounts
Revises: 0199_announcement_request_key
"""

from __future__ import annotations

from alembic import op

revision = "0200_linked_model_accounts"
down_revision = "0199_announcement_request_key"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the columns; a link there already was made by signing in."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_model_account_handles "
        "ADD COLUMN IF NOT EXISTS identity_key TEXT, ADD COLUMN IF NOT EXISTS connection_id TEXT"
    )
    op.execute(
        "ALTER TABLE agent_local_login_identities "
        "ADD COLUMN IF NOT EXISTS owner_proven BOOLEAN NOT NULL DEFAULT TRUE"
    )


def downgrade() -> None:
    """Drop them."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_local_login_identities DROP COLUMN IF EXISTS owner_proven")
    op.execute(
        "ALTER TABLE agent_model_account_handles "
        "DROP COLUMN IF EXISTS identity_key, DROP COLUMN IF EXISTS connection_id"
    )
