"""Name the pinned host in a new chat's work notification while new chats are pinned.

``agent_work_available`` names the one host that can take the work it
announces: the host a retained conversation's group lives on (``0092``).
Otherwise it is empty, and the control plane wakes one waiting host for it,
then the next each time a woken host's claim finds nothing. While an operator
pins new chats to one host (``agent_runner_policy.active_host``), only that
host can take a turn of a conversation that has no group yet, so an empty
notification walked the waiting hosts one claim at a time until it reached
that host, or until that host's own wait ran out.

Such a turn's notification now names the pinned host. A conversation that has
a group in any state but the four 0092 names, a cold one above all, is still
announced to every host: restoring a group ignores the pin. The pin is read
when the row's trigger fires, as the group's host is, so a pin moved afterwards
is found when the hosts' waits time out, as before. Only the function changes.
No table is locked, and the control plane being replaced reads the payload the
same way: a host name wakes that host.

Revision ID: 0129_pinned_new_chat_wakes
Revises: 0127_drop_operator_allowances
"""

from __future__ import annotations

from alembic import op

revision = "0129_pinned_new_chat_wakes"
down_revision = "0127_drop_operator_allowances"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Name the pinned host for a conversation with no group while new chats are pinned."""
    op.execute(
        """
        CREATE OR REPLACE FUNCTION agent_notify_work_available() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify(
                'agent_work_available',
                COALESCE(
                    (
                        SELECT g.host
                        FROM agent_thread_sandbox_memberships m
                        JOIN agent_sandboxes g ON g.id = m.sandbox_id
                        WHERE m.thread_id = NEW.thread_id
                          AND g.state IN ('provisioning', 'starting', 'running', 'stopped')
                    ),
                    (
                        SELECT p.active_host
                        FROM agent_runner_policy p
                        WHERE p.id
                          AND NOT EXISTS (
                              SELECT 1 FROM agent_thread_sandbox_memberships m
                              WHERE m.thread_id = NEW.thread_id
                          )
                    ),
                    ''
                )
            );
            RETURN NULL;
        END;
        $$
        """
    )


def downgrade() -> None:
    """Announce a new chat to every host again, pinned or not (0092's function)."""
    op.execute(
        """
        CREATE OR REPLACE FUNCTION agent_notify_work_available() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify(
                'agent_work_available',
                COALESCE(
                    (
                        SELECT g.host
                        FROM agent_thread_sandbox_memberships m
                        JOIN agent_sandboxes g ON g.id = m.sandbox_id
                        WHERE m.thread_id = NEW.thread_id
                          AND g.state IN ('provisioning', 'starting', 'running', 'stopped')
                    ),
                    ''
                )
            );
            RETURN NULL;
        END;
        $$
        """
    )
