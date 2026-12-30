"""Keep with each user's GitHub connection the API address that was set when they connected.

After a change of the address their token is not used until they connect again
(``source_control/github_user_token.py``). Every connection made until now counts as made for the
address that is in effect, so nobody has to connect again because of the update. That is the saved
setting, also where the environment gave it on the first start: it is imported then, and an absent
one is its default.

The address is the default of the new column, so the rows are not written and the change waits for
the lock of the table at most ``lock_timeout``. The control plane that this release replaces reads
and writes connections as before. One that it adds gets that address too. Where a user connects
again there, the row keeps the address that it has, also if another one is set by then. This release
always writes the address itself. The downgrade drops the column.

Revision ID: 0214_github_token_address
Revises: 0213_sign_up_domains_setting
"""

from __future__ import annotations

from alembic import op

revision = "0214_github_token_address"
down_revision = "0213_sign_up_domains_setting"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_ADD_SQL = """
DO $$
DECLARE in_effect TEXT;
BEGIN
    SELECT NULLIF(rtrim(btrim("values" ->> 'github_api_url'), '/'), '') INTO in_effect
    FROM agent_settings WHERE id;
    EXECUTE format(
        'ALTER TABLE agent_github_accounts ADD COLUMN connected_to TEXT NOT NULL DEFAULT %L',
        COALESCE(in_effect, 'https://api.github.com')
    );
END $$
"""


def upgrade() -> None:
    """Give each connection the address in effect."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_ADD_SQL)


def downgrade() -> None:
    """Forget the addresses."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_github_accounts DROP COLUMN IF EXISTS connected_to")
