"""Give the settings of every server, the compute defaults and one server's settings a revision.

- ``agent_runner_policy.host_settings_revision`` counts the changes of ``host_settings`` and
  ``active_host``, the server for new sandboxes.
- ``agent_runner_policy.compute_defaults_revision`` counts those of ``compute_defaults``.
- ``agent_runner_hosts.settings_revision`` counts those of ``settings_desired`` and
  ``slots_desired``.

Every row starts at 0. A change raises its revision by one, and its audit record holds the
new one.

Adding a column with a constant default changes only the catalog. It takes the table's
``ACCESS EXCLUSIVE`` lock, for which the revision waits at most ``lock_timeout`` (five seconds)
and otherwise fails with nothing changed. The control plane this release replaces neither
writes nor reads the columns: what it changes meanwhile raises no revision, and no request
sends one yet. The downgrade drops them.

Revision ID: 0196_configuration_revisions
Revises: 0195_forget_unused_sandbox
"""

from __future__ import annotations

from alembic import op

revision = "0196_configuration_revisions"
down_revision = "0195_forget_unused_sandbox"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the three revisions, 0 for every row."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        "ALTER TABLE agent_runner_policy "
        "ADD COLUMN IF NOT EXISTS host_settings_revision BIGINT NOT NULL DEFAULT 0, "
        "ADD COLUMN IF NOT EXISTS compute_defaults_revision BIGINT NOT NULL DEFAULT 0"
    )
    op.execute(
        "ALTER TABLE agent_runner_hosts "
        "ADD COLUMN IF NOT EXISTS settings_revision BIGINT NOT NULL DEFAULT 0"
    )


def downgrade() -> None:
    """Drop the revisions."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_runner_hosts DROP COLUMN IF EXISTS settings_revision")
    op.execute(
        "ALTER TABLE agent_runner_policy "
        "DROP COLUMN IF EXISTS compute_defaults_revision, "
        "DROP COLUMN IF EXISTS host_settings_revision"
    )
