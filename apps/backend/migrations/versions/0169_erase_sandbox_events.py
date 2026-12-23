"""Let erasure delete the history of the erased account's sandboxes.

``agent_sandbox_events`` is append-only: ``agent_reject_sandbox_event_mutation``
refuses every update, delete and truncate. Every sandbox has events, because
``agent_record_sandbox_lifecycle_event`` appends one when the sandbox is
created. Erasure deletes an account's rows children first, reached the history
of the account's deleted sandboxes and was refused, so an account that ever had
a sandbox could not be erased.

The function now lets a row be deleted while the transaction has set
``agent.erasing_account`` (``set_config(..., true)``, which ends with the
transaction) to the account that owns the row's sandbox. Erasure sets it.
Every update and truncate, and every other delete, is refused as before.

The function is replaced in place: no row changes, and no table is locked. The
control plane this release replaces never deletes sandbox events, so it serves
on this revision unchanged.

The downgrade restores the function that refuses every change, and refuses
nothing.

Revision ID: 0169_erase_sandbox_events
Revises: 0166_disconnected_mcp_secrets
"""

from __future__ import annotations

from alembic import op

revision = "0169_erase_sandbox_events"
down_revision = "0166_disconnected_mcp_secrets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Allow erasure, and only erasure, to delete the erased account's sandbox history."""
    op.execute(
        """
        CREATE OR REPLACE FUNCTION agent_reject_sandbox_event_mutation() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
                DECLARE
                    erasing TEXT := current_setting('agent.erasing_account', true);
                BEGIN
                    -- Once set in a session, the setting reads as '' in later transactions.
                    IF TG_OP = 'DELETE' AND erasing <> '' AND EXISTS (
                        SELECT 1 FROM agent_sandboxes s
                        WHERE s.id = OLD.sandbox_id AND s.user_id = erasing
                    ) THEN
                        RETURN OLD;
                    END IF;
                    RAISE EXCEPTION 'agent_sandbox_events is append-only';
                END;
                $$
        """
    )


def downgrade() -> None:
    """Refuse every change to sandbox events again."""
    op.execute(
        """
        CREATE OR REPLACE FUNCTION agent_reject_sandbox_event_mutation() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
                BEGIN
                    RAISE EXCEPTION 'agent_sandbox_events is append-only';
                END;
                $$
        """
    )
