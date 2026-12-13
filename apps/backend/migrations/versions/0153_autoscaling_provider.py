"""Let the autoscaling policy grow its pool with Chameleon as well as CloudLab.

The singleton ``agent_cloudlab_autoscaling_policy`` gains ``provider_id``, the
provider whose servers the controller creates: ``cloudlab`` or ``chameleon``
(``docs/agents/specs/2026-12-13-chameleon-provider.md``). The existing row and
its members are CloudLab's, which the default records. The tables keep their
names: renaming them would change no behaviour.

Adding a column with a constant default rewrites no row, and the table holds
one. The statement takes the policy table's lock, which only an
administrator's save and the controller's poll hold briefly, so it waits at
most ``lock_timeout`` (five seconds): a long transaction fails the migration,
which rolls back with nothing changed and can be applied again. The control
plane this release replaces reads the policy with ``SELECT *`` and ignores the
new column, so it serves on this revision until its replacement does.

The downgrade drops the column. A policy that named Chameleon then reads as
CloudLab's with a Chameleon account, which the older control plane refuses to
act on, so it is disabled first.

Revision ID: 0153_autoscaling_provider
Revises: 0152_native_import_default
"""

from __future__ import annotations

from alembic import op

revision = "0153_autoscaling_provider"
down_revision = "0152_native_import_default"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Record which provider the autoscaling pool grows with."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_cloudlab_autoscaling_policy
            ADD COLUMN provider_id TEXT DEFAULT 'cloudlab' NOT NULL,
            ADD CONSTRAINT agent_cloudlab_autoscaling_policy_provider_check
                CHECK (provider_id IN ('cloudlab', 'chameleon'))
        """
    )


def downgrade() -> None:
    """Forget the provider; a Chameleon policy is disabled first."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        UPDATE agent_cloudlab_autoscaling_policy
           SET enabled = FALSE
         WHERE provider_id <> 'cloudlab'
        """
    )
    op.execute("ALTER TABLE agent_cloudlab_autoscaling_policy DROP COLUMN provider_id")
