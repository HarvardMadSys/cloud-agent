"""Keep with each CloudLab account the address that its token was entered for.

A token is sent only there: after a change of the CloudLab API address the account needs it entered
again (``storage/_sql/compute_accounts.py``). The tokens saved until now stay good for the address
that is in effect. That is the saved setting, also where the environment gave it on the first start:
it is imported then, and an absent one is its default, which is no address. While CloudLab is off
nobody can tell which address a token was entered for, and the account has none.

``reported_address`` is the address for which administrators were told that the account needs its
token, so that they are told once.

Adding the columns changes only the catalog. The update writes the few rows of that table, and both
wait for its lock at most ``lock_timeout``. The control plane that this release replaces reads and
writes accounts as before. An account that it adds meanwhile has no address, and needs its token
again. A token that it replaces meanwhile keeps the address of the former one, so it is asked for
again if the address was changed in that time.

The downgrade drops the columns, and the release before sends every token to the address in effect.
An update after it records the address of that moment for every account, whichever one its token was
entered for.

Revision ID: 0212_account_address
Revises: 0211_lease_revision
"""

from __future__ import annotations

from alembic import op

revision = "0212_account_address"
down_revision = "0211_lease_revision"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_IN_EFFECT_SQL = """
UPDATE agent_compute_connections
SET entered_for = NULLIF(rtrim(btrim(s."values" ->> 'compute.cloudlab_api_url'), '/'), '')
FROM agent_settings s
WHERE s.id AND provider_id = 'cloudlab'
"""


def upgrade() -> None:
    """Give each CloudLab account the address in effect."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_compute_connections "
        "ADD COLUMN entered_for TEXT, ADD COLUMN reported_address TEXT"
    )
    op.execute(_IN_EFFECT_SQL)


def downgrade() -> None:
    """Forget the addresses."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_compute_connections "
        "DROP COLUMN IF EXISTS entered_for, DROP COLUMN IF EXISTS reported_address"
    )
