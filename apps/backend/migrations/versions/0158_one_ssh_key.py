"""One SSH key for every machine, named once in Settings → Compute.

Revision 0157 gave CloudLab's and Chameleon's defaults one key each, while the
auto-scaling policy, Server setup and every existing SSH server still named
their own. Now ``agent_runner_policy.compute_defaults ->> 'ssh_connection_id'``
names the one saved SSH key every server and Server setup's machine sign in
with, and nothing else names a key for new work.

The upgrade names, when no key is named yet, the first saved SSH key of:
Server setup's machine, CloudLab's defaults, Chameleon's defaults, the
auto-scaling policy, and the newest server. The order favours a key machines
already trust: a CloudLab or Chameleon node installs whichever key it is
given, while Server setup's machine and an existing SSH server trust only the
key installed on them. While auto-scaling is on, a verified key comes first:
its next acquisition refuses any other, and the key it uses cannot be checked
until it is paused. It removes ``ssh_connection_id`` from both providers'
defaults and drops the auto-scaling policy's ``ssh_connection_id`` column.
Servers already added keep the key they were added with.

The downgrade restores the column, filled with the one key for a policy that
names an account, names the key in both providers' defaults, and forgets the
one key.

Revision ID: 0158_one_ssh_key
Revises: 0157_provider_sign_in_key
"""

from __future__ import annotations

from alembic import op

revision = "0158_one_ssh_key"
down_revision = "0157_provider_sign_in_key"
branch_labels = None
depends_on = None

_PROVIDERS = ("cloudlab", "chameleon")


def upgrade() -> None:
    """Name the one key from the keys in use, then forget the others."""
    op.execute(
        """
        WITH used AS (
            SELECT compute_defaults #>> '{automatic_setup,request,control,connection_id}'
                       AS key,
                   0 AS rank, updated_at AS at
            FROM agent_runner_policy WHERE id
            UNION ALL
            SELECT compute_defaults #>> '{cloudlab,ssh_connection_id}', 1, updated_at
            FROM agent_runner_policy WHERE id
            UNION ALL
            SELECT compute_defaults #>> '{chameleon,ssh_connection_id}', 2, updated_at
            FROM agent_runner_policy WHERE id
            UNION ALL
            SELECT ssh_connection_id, 3, updated_at
            FROM agent_cloudlab_autoscaling_policy
            UNION ALL
            SELECT COALESCE(ssh_connection_id, connection_id), 4, created_at
            FROM agent_compute_allocations
        ),
        pool AS (
            SELECT COALESCE(bool_or(enabled), FALSE) AS running
            FROM agent_cloudlab_autoscaling_policy
        ),
        chosen AS (
            SELECT used.key
            FROM used
            JOIN agent_compute_connections c
              ON c.id = used.key AND c.provider_id = 'existing_ssh'
            CROSS JOIN pool
            ORDER BY (pool.running AND c.status <> 'verified'), used.rank, used.at DESC
            LIMIT 1
        )
        UPDATE agent_runner_policy
        SET compute_defaults = jsonb_set(compute_defaults, '{ssh_connection_id}', to_jsonb(chosen.key))
        FROM chosen
        WHERE agent_runner_policy.id
          AND COALESCE(compute_defaults ->> 'ssh_connection_id', '') = ''
        """
    )
    for provider in _PROVIDERS:
        op.execute(
            f"""
            UPDATE agent_runner_policy
            SET compute_defaults = jsonb_set(
                    compute_defaults,
                    '{{{provider}}}',
                    (compute_defaults -> '{provider}') - 'ssh_connection_id'
                )
            WHERE id AND compute_defaults -> '{provider}' ? 'ssh_connection_id'
            """
        )
    op.execute("ALTER TABLE agent_cloudlab_autoscaling_policy DROP COLUMN ssh_connection_id")


def downgrade() -> None:
    """Give the policy and both providers' defaults the one key again."""
    op.execute(
        """
        ALTER TABLE agent_cloudlab_autoscaling_policy
        ADD COLUMN ssh_connection_id TEXT
        CONSTRAINT agent_cloudlab_autoscaling_policy_ssh_connection_id_fkey
        REFERENCES agent_compute_connections(id) ON DELETE RESTRICT
        """
    )
    op.execute(
        """
        UPDATE agent_cloudlab_autoscaling_policy p
        SET ssh_connection_id = r.compute_defaults ->> 'ssh_connection_id'
        FROM agent_runner_policy r
        WHERE r.id AND p.connection_id IS NOT NULL
          AND r.compute_defaults ->> 'ssh_connection_id' IN (
              SELECT id FROM agent_compute_connections WHERE provider_id = 'existing_ssh'
          )
        """
    )
    for provider in _PROVIDERS:
        op.execute(
            f"""
            UPDATE agent_runner_policy
            SET compute_defaults = jsonb_set(
                    compute_defaults,
                    '{{{provider}}}',
                    COALESCE(compute_defaults -> '{provider}', '{{}}'::jsonb)
                        || jsonb_build_object(
                            'ssh_connection_id', compute_defaults ->> 'ssh_connection_id'
                        )
                )
            WHERE id AND COALESCE(compute_defaults ->> 'ssh_connection_id', '') <> ''
            """
        )
    op.execute(
        """
        UPDATE agent_runner_policy
        SET compute_defaults = compute_defaults - 'ssh_connection_id'
        WHERE id
        """
    )
