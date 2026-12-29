"""Let the settings revision of a server that is added never repeat an earlier server's.

A server can be removed and added again under its name, and its audit records stay. Were the
revision of the new row to start at 0 as well, it would reach the numbers of the old one: a review
of the old server's settings would pass for one of the new server's, and an old record for the
missing record of a new change.

A new row now takes the start of its revisions from a sequence that goes up by a million. The rows
that exist take a new start too, since one of them may already be the second of its name. No
request names a revision of theirs before this release.

It starts above every number in the rows and the audit records, which hold the numbers given before
a downgrade.

The sequence and the default change only the catalog, under the table's ``ACCESS EXCLUSIVE`` lock,
for which the revision waits at most ``lock_timeout`` (five seconds) and otherwise fails with
nothing changed. The control plane this release replaces goes on raising a revision by one. The
downgrade restores the default 0 and keeps the revisions.

Revision ID: 0201_settings_revision_start
Revises: 0200_settled_outcome
"""

from __future__ import annotations

from alembic import op

revision = "0201_settings_revision_start"
down_revision = "0200_settled_outcome"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_CREATE_SEQUENCE_SQL = """
DO $$
DECLARE
    highest bigint;
BEGIN
    SELECT GREATEST(
        (SELECT max(settings_revision) FROM agent_runner_hosts),
        (SELECT max((details ->> 'revision')::bigint) FROM agent_admin_audit_log
         WHERE target_type = 'host' AND jsonb_typeof(details -> 'revision') = 'number'),
        0
    ) INTO highest;
    EXECUTE format(
        'CREATE SEQUENCE agent_runner_hosts_settings_revision_seq '
        'START WITH %s INCREMENT BY 1000000',
        (highest / 1000000 + 1) * 1000000
    );
END $$
"""


def upgrade() -> None:
    """Start the revisions of each server a million apart."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_CREATE_SEQUENCE_SQL)
    op.execute(
        "ALTER TABLE agent_runner_hosts ALTER COLUMN settings_revision "
        "SET DEFAULT nextval('agent_runner_hosts_settings_revision_seq')"
    )
    op.execute(
        "ALTER SEQUENCE agent_runner_hosts_settings_revision_seq "
        "OWNED BY agent_runner_hosts.settings_revision"
    )
    op.execute("UPDATE agent_runner_hosts SET settings_revision = DEFAULT")


def downgrade() -> None:
    """Start at 0 again."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_runner_hosts ALTER COLUMN settings_revision SET DEFAULT 0")
    op.execute("DROP SEQUENCE IF EXISTS agent_runner_hosts_settings_revision_seq")
