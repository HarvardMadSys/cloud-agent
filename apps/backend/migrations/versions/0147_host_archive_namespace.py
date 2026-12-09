"""Record the lifecycle archive namespace each host writes under.

The control plane signs each archive request a host makes, for the one object
it names, after checking the host is entitled to it. A lifecycle archive's key
names a namespace: the SHA-256 digest of the Compose project name of the host
deployment that wrote it. That name is not secret, and hosts may share it.
``archive_namespace`` keeps the one named by the first lifecycle request
granted to a host after its enrollment, and the host's credential may use no
other. A refused request records none. What keeps a host out of another
host's lifecycle archives is that the key's sandbox must be one it holds now,
at that generation. Re-enrollment clears the column.

Adding a nullable column changes only the catalog, and the ``CHECK`` reads a
table of one row per host, but both need the table's ``ACCESS EXCLUSIVE``
lock, which every heartbeat contends for. The revision waits at most
``lock_timeout`` (five seconds) for it: a long transaction fails the
migration, which rolls back with nothing changed and can be applied again.
The control plane this release replaces never reads the column.

The downgrade drops the column; a host records its namespace again after the
next upgrade.

Revision ID: 0147_host_archive_namespace
Revises: 0146_owner_phone_code_purposes
"""

from __future__ import annotations

from alembic import op

revision = "0147_host_archive_namespace"
down_revision = "0146_owner_phone_code_purposes"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the namespace a host's lifecycle archives are kept under."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_runner_hosts
            ADD COLUMN archive_namespace TEXT,
            ADD CONSTRAINT agent_runner_hosts_archive_namespace_check
                CHECK (archive_namespace ~ '^[0-9a-f]{64}$')
        """
    )


def downgrade() -> None:
    """Forget every host's recorded namespace."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_runner_hosts DROP COLUMN archive_namespace")
