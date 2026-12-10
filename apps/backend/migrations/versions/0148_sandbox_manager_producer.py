"""Store the Sandbox Manager's producer ID in profiling records.

A profiling record names the producers that contributed to it: in
``producers``, ``timing_sources`` and ``missing_producers``, in the fragments a
producer still owed or cut short (``missing_fragments`` and
``truncated_fragments``, each ``<producer>:<call>`` and an optional stage), and
as the ``source`` of each stage and milestone. The Sandbox Manager contributes
as ``sandbox_manager``, and the admin pages know it by that ID alone. This
revision rewrites the records stored with ``broker`` in place: each of those
places reads ``sandbox_manager`` instead, and a stage, span or milestone name,
or a ``failure_stage``, that is ``broker`` or begins with ``broker_`` or
``broker.`` begins with ``sandbox_manager`` instead. Nothing else in a record
changes: not its facts, span attributes or timings, and not the stored
``payload_hash``, which identifies the payload its producer sent, so a
redelivery of that payload is still a duplicate.

The update reads the table once and locks only the rows it rewrites, which no
writer changes: a record is stored once and never updated. The control plane
this release replaces serves on this revision unchanged. Records the earlier
release stores after the migration, until its control plane and hosts are
replaced, keep ``broker``, and the admin pages show that ID as it is.

The downgrade leaves every record as it is: the earlier release shows both IDs
as the Sandbox Manager.

Revision ID: 0148_sandbox_manager_producer
Revises: 0147_host_archive_namespace
"""

from __future__ import annotations

from alembic import op

revision = "0148_sandbox_manager_producer"
down_revision = "0147_host_archive_namespace"
branch_labels = None
depends_on = None

# Rewrites one value of a record. The upgrade creates it, uses it and drops it
# in its one transaction, so no release ever sees it. ``field`` is the key the
# value sits under, and an array's items sit under the array's key. Facts and
# span attributes are copied unread: only the producer lists, the fragment lists
# and the stage, span and milestone trees name a producer.
_RENAME_FUNCTION_SQL = r"""
CREATE FUNCTION agent_sandbox_manager_named(value jsonb, field text)
    RETURNS jsonb
    LANGUAGE plpgsql
    IMMUTABLE
    AS $$
    BEGIN
        CASE jsonb_typeof(value)
        WHEN 'object' THEN
            RETURN COALESCE(
                (
                    SELECT jsonb_object_agg(
                        key,
                        CASE
                            WHEN key IN ('facts', 'attributes') THEN item
                            ELSE agent_sandbox_manager_named(item, key)
                        END
                    )
                    FROM jsonb_each(value) AS entry(key, item)
                ),
                value
            );
        WHEN 'array' THEN
            RETURN COALESCE(
                (
                    SELECT jsonb_agg(
                        agent_sandbox_manager_named(item, field) ORDER BY position
                    )
                    FROM jsonb_array_elements(value) WITH ORDINALITY AS entry(item, position)
                ),
                value
            );
        WHEN 'string' THEN
            RETURN to_jsonb(
                CASE
                    WHEN field IN ('producers', 'timing_sources', 'missing_producers', 'source')
                        THEN regexp_replace(value #>> '{}', '^broker$', 'sandbox_manager')
                    WHEN field IN ('missing_fragments', 'truncated_fragments')
                        THEN regexp_replace(value #>> '{}', '^broker:', 'sandbox_manager:')
                    WHEN field IN ('stage', 'name', 'failure_stage')
                        THEN regexp_replace(value #>> '{}', '^broker(?=[_.]|$)', 'sandbox_manager')
                    ELSE value #>> '{}'
                END
            );
        ELSE
            RETURN value;
        END CASE;
    END
    $$
"""


def upgrade() -> None:
    """Rewrite ``broker`` to ``sandbox_manager`` wherever a stored record names a producer."""
    op.execute(_RENAME_FUNCTION_SQL)
    op.execute(
        """
        UPDATE agent_operation_measurements
        SET record = agent_sandbox_manager_named(record, '')
        WHERE strpos(record::text, '"broker') > 0
          AND agent_sandbox_manager_named(record, '') <> record
        """
    )
    op.execute("DROP FUNCTION agent_sandbox_manager_named(jsonb, text)")


def downgrade() -> None:
    """Leave the records as they are: the earlier release reads both producer IDs."""
