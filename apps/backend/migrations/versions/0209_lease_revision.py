"""Give the lease settings of each server a revision.

``agent_compute_allocations.policy_revision`` counts the changes of ``policy`` and
``management_mode``. ``revision`` counts more than those, such as a release.

As for a server's own settings (``0201_settings_revision_start``), each row starts at a number from
a sequence that goes up by a million. A server that moves to a new node, or is added again under
its name, has another allocation, and its numbers must not repeat those that were reviewed. The
sequence starts above the numbers in the audit records, which stay after a downgrade.

Adding the column writes every row of the table, which has one for each server ever rented or
added, under its ``ACCESS EXCLUSIVE`` lock. The revision waits for the lock at most
``lock_timeout`` (five seconds) and otherwise fails with nothing changed. The control plane this
release replaces neither writes nor reads the column. The downgrade drops it with its sequence.

Revision ID: 0209_lease_revision
Revises: 0207_given_up_indexes
"""

from __future__ import annotations

from alembic import op

revision = "0209_lease_revision"
down_revision = "0207_given_up_indexes"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_CREATE_SEQUENCE_SQL = """
DO $$
DECLARE
    highest bigint;
BEGIN
    SELECT COALESCE(max((details ->> 'revision')::bigint), 0) INTO highest
    FROM agent_admin_audit_log
    WHERE action = 'agent.compute.allocation.policy'
      AND jsonb_typeof(details -> 'revision') = 'number';
    EXECUTE format(
        'CREATE SEQUENCE agent_compute_allocations_policy_revision_seq '
        'START WITH %s INCREMENT BY 1000000',
        (highest / 1000000 + 1) * 1000000
    );
END $$
"""


def upgrade() -> None:
    """Start the lease revisions of each server a million apart."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_CREATE_SEQUENCE_SQL)
    op.execute(
        "ALTER TABLE agent_compute_allocations ADD COLUMN policy_revision BIGINT NOT NULL "
        "DEFAULT nextval('agent_compute_allocations_policy_revision_seq')"
    )
    op.execute(
        "ALTER SEQUENCE agent_compute_allocations_policy_revision_seq "
        "OWNED BY agent_compute_allocations.policy_revision"
    )


def downgrade() -> None:
    """Drop the column, and the sequence it owns."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_compute_allocations DROP COLUMN IF EXISTS policy_revision")
