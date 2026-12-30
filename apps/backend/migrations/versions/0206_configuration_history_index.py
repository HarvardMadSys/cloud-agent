"""Index the audit records of the configuration, for its history.

The history reads the newest records that changed a setting. Where many records of other actions
are newer, it read all of those as well: about 50 ms for each 200,000.

The index holds the actions that save a part of the configuration, and no other record. The list
also has those of the parts that a later release saves in the same way. An action that is not in it
needs a new index; a test compares the list with the code.

No row changes. The control plane this release replaces keeps writing, so the index is built
``CONCURRENTLY``, in an autocommit block. An interrupted build leaves an invalid index; running the
migration again drops it and builds it again. That control plane serves on this revision.

The downgrade drops the index, and refuses nothing.

Revision ID: 0206_configuration_history_index
Revises: 0205_record_notes_index
"""

from __future__ import annotations

from alembic import op

revision = "0206_configuration_history_index"
down_revision = "0205_record_notes_index"
branch_labels = None
depends_on = None

INDEX = "idx_agent_admin_audit_configuration"
ACTIONS = (
    "agent.settings.update",
    "agent.host_settings.set",
    "agent.runner_host.set_active",
    "agent.runner_host.set_settings",
    "agent.runner_host.set_slots",
    "agent.sandbox_archive_settings.set",
    "agent.compute.defaults.set",
    "agent.compute.ssh_key.set",
    "agent.compute.cloudlab_defaults.set",
    "agent.compute.chameleon_defaults.set",
    "agent.compute.server_setup.set",
    "agent.compute.cloudlab_autoscaling.set",
    "agent.compute.allocation.policy",
)


def upgrade() -> None:
    """Build the index, holding off no write."""
    actions = ", ".join(f"'{action}'" for action in ACTIONS)
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
        op.execute(
            f"CREATE INDEX CONCURRENTLY {INDEX} ON agent_admin_audit_log (id DESC) "
            f"WHERE action IN ({actions})"
        )


def downgrade() -> None:
    """Drop the index, holding off no write."""
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
