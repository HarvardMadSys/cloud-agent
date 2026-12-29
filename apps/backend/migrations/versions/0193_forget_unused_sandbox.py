"""Let the control plane remove a sandbox that no turn ever got, with its automatic history.

A new chat's sandbox is on record, with its server, before the server makes it. When the server
could not, the chat stayed with that server. The control plane now removes the record, so that any
server may take the chat. ``agent_sandbox_events`` refused that: it is append-only, and every
sandbox has the event of its creation.

``agent_reject_sandbox_event_mutation`` now also lets a row be deleted while the transaction has
set ``agent.forgetting_sandbox`` to the row's sandbox, if the database wrote the row itself
(``source = 'system'``). Every other change is refused as before, erasure excepted.

The function is replaced in place: no row changes, and no table is locked. The control plane this
release replaces never sets the setting, so it serves on this revision unchanged. The downgrade
restores the function as it was, and refuses nothing.

Revision ID: 0193_forget_unused_sandbox
Revises: 0192_trajectory_times
"""

from __future__ import annotations

from alembic import op

revision = "0193_forget_unused_sandbox"
down_revision = "0192_trajectory_times"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Allow the automatic history of one named sandbox to be deleted."""
    op.execute(
        """
        CREATE OR REPLACE FUNCTION agent_reject_sandbox_event_mutation() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
                DECLARE
                    erasing TEXT := current_setting('agent.erasing_account', true);
                BEGIN
                    -- Once set in a session, a setting reads as '' in later transactions.
                    IF TG_OP = 'DELETE' AND erasing <> '' AND EXISTS (
                        SELECT 1 FROM agent_sandboxes s
                        WHERE s.id = OLD.sandbox_id AND s.user_id = erasing
                    ) THEN
                        RETURN OLD;
                    END IF;
                    IF TG_OP = 'DELETE' AND OLD.source = 'system'
                        AND OLD.sandbox_id = current_setting('agent.forgetting_sandbox', true)
                    THEN
                        RETURN OLD;
                    END IF;
                    RAISE EXCEPTION 'agent_sandbox_events is append-only';
                END;
                $$
        """
    )


def downgrade() -> None:
    """Allow only erasure to delete sandbox events again."""
    op.execute(
        """
        CREATE OR REPLACE FUNCTION agent_reject_sandbox_event_mutation() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
                DECLARE
                    erasing TEXT := current_setting('agent.erasing_account', true);
                BEGIN
                    -- Once set in a session, a setting reads as '' in later transactions.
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
