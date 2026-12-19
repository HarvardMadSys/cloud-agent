"""One SSH key for every new CloudLab or Chameleon server, named in Settings.

Add server asked for the SSH key each new server signs in with, and CloudLab
and Chameleon defaults held a separate SSH public key to install on new nodes;
the two had to belong together, and nothing made them. A provider's defaults
(``agent_runner_policy.compute_defaults -> <provider>``) now name the saved SSH
key itself, at ``ssh_connection_id``: every new server signs in with it, and
its public half is the key the node installs. The pasted public key is gone.

The upgrade names, for each provider whose defaults name no key yet, the key
its auto-scaling policy uses, or else the key of its newest server, when that
key is still saved. It removes ``ssh_public_key`` from both providers'
defaults, from every CloudLab and Chameleon server's configuration, and from
the auto-scaling policy's: no release from this one on reads it, and its
configuration models refuse an unknown field.

The downgrade removes ``ssh_connection_id`` from the defaults, which the
release before refuses as an unknown field. A removed public key is not
restored: the release before installs the server key's public half without
one, as it does for a blank one.

Revision ID: 0157_provider_sign_in_key
Revises: 0156_subscription_models
"""

from __future__ import annotations

from alembic import op

revision = "0157_provider_sign_in_key"
down_revision = "0156_subscription_models"
branch_labels = None
depends_on = None

_PROVIDERS = ("cloudlab", "chameleon")


def upgrade() -> None:
    """Name each provider's sign-in key and forget the pasted public keys."""
    for provider in _PROVIDERS:
        op.execute(
            f"""
            WITH used AS (
                SELECT p.ssh_connection_id AS key, 0 AS rank, p.updated_at AS at
                FROM agent_cloudlab_autoscaling_policy p
                WHERE p.provider_id = '{provider}' AND p.ssh_connection_id IS NOT NULL
                UNION ALL
                SELECT a.ssh_connection_id, 1, a.created_at
                FROM agent_compute_allocations a
                WHERE a.provider_id = '{provider}' AND a.ssh_connection_id IS NOT NULL
            ),
            chosen AS (
                SELECT used.key
                FROM used
                JOIN agent_compute_connections c
                  ON c.id = used.key AND c.provider_id = 'existing_ssh'
                ORDER BY used.rank, used.at DESC
                LIMIT 1
            )
            UPDATE agent_runner_policy
            SET compute_defaults = jsonb_set(
                    compute_defaults,
                    '{{{provider}}}',
                    COALESCE(compute_defaults -> '{provider}', '{{}}'::jsonb)
                        || jsonb_build_object('ssh_connection_id', chosen.key)
                )
            FROM chosen
            WHERE agent_runner_policy.id
              AND COALESCE(compute_defaults #>> '{{{provider},ssh_connection_id}}', '') = ''
            """
        )
        op.execute(
            f"""
            UPDATE agent_runner_policy
            SET compute_defaults = jsonb_set(
                    compute_defaults,
                    '{{{provider}}}',
                    (compute_defaults -> '{provider}') - 'ssh_public_key'
                )
            WHERE id AND compute_defaults -> '{provider}' ? 'ssh_public_key'
            """
        )
    op.execute(
        """
        UPDATE agent_compute_allocations
        SET configuration = configuration - 'ssh_public_key'
        WHERE provider_id IN ('cloudlab', 'chameleon') AND configuration ? 'ssh_public_key'
        """
    )
    # An acquisition awaiting placement, or a release of an unplaced
    # experiment, resumes from the configuration it checkpointed, which the
    # provider validates again: only CloudLab and Chameleon ever held the key.
    op.execute(
        """
        UPDATE agent_compute_operations
        SET result = result #- '{resource_ref,config,ssh_public_key}'
        WHERE result #> '{resource_ref,config}' ? 'ssh_public_key'
        """
    )
    op.execute(
        """
        UPDATE agent_cloudlab_autoscaling_policy
        SET configuration = configuration - 'ssh_public_key'
        WHERE configuration ? 'ssh_public_key'
        """
    )


def downgrade() -> None:
    """Forget the sign-in keys the defaults name; new servers ask for one again."""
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
