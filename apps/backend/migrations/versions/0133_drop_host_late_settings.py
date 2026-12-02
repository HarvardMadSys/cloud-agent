"""Drop the record of late host-setting imports.

``0110_host_late_settings`` added ``agent_runner_hosts.settings_late_imported``
for hosts whose first settings import had completed before the runner lease
became a host setting: it listed each later setting that host's report had
already been offered, so the host imported it once. This release imports a
host's environment values in its first complete report only, and that report
carries every setting the host applies, so nothing reads or writes the column.
The product has not been released, so no host whose first import predates the
lease setting is kept running beside this one, and the column is dropped.

The drop takes ``agent_runner_hosts``'s ``ACCESS EXCLUSIVE`` lock for a catalog
change only: the column is marked dropped, and no row is rewritten. The control
plane being replaced writes and returns the column in every host heartbeat, so
if it is still serving when this revision runs, its heartbeats fail until it is
replaced; the upgrade notes say how to apply this revision with it stopped.

A downgrade adds the column back as ``0110`` made it, empty for every host. The
release it returns to then offers each host's reported lease once more, which
imports nothing that host's first import or an administrator already decided.

Revision ID: 0133_drop_host_late_settings
Revises: 0131_thread_stats_resume_state
"""

from __future__ import annotations

from alembic import op

revision = "0133_drop_host_late_settings"
down_revision = "0131_thread_stats_resume_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Drop the column."""
    op.execute("ALTER TABLE agent_runner_hosts DROP COLUMN settings_late_imported")


def downgrade() -> None:
    """Add the column back, as ``0110`` made it."""
    op.execute(
        "ALTER TABLE agent_runner_hosts "
        "ADD COLUMN settings_late_imported TEXT[] NOT NULL DEFAULT '{}'::text[]"
    )
