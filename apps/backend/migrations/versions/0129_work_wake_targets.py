"""Name the turn, or the pinned host, in every work notification.

``agent_work_available`` named the one host that can take the work it
announces, the host a retained conversation's group lives on (``0092``), and
was otherwise empty. The control plane now wakes one waiting host for such a
change, then the next each time a woken host's claim finds nothing, until a
claim takes the work. To know which claim did, the notification now names the
turn: ``:`` and the job's id. For a turn that ended it names the next queued
turn of its conversation, the work that end releases, or the ended turn itself
when nothing is queued behind it. Host names cannot start with ``:``.

While an operator pins new chats to one host (``agent_runner_policy.active_host``),
only that host can take a turn of a conversation that has no group yet, so such
a notification names the pinned host instead, as 0092 names a group's host. A
conversation that has a group in any state but the four 0092 names, a cold one
above all, is still announced to every host: restoring a group ignores the pin.

The host and the pin are read when the row's trigger fires, so a group moved
or a pin changed afterwards is found when the hosts' waits time out, as before.
Only the function changes, and no table is locked.

Revision ID: 0129_work_wake_targets
Revises: 0127_drop_operator_allowances
"""

from __future__ import annotations

from alembic import op

revision = "0129_work_wake_targets"
down_revision = "0127_drop_operator_allowances"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Name the group's host, the pinned host, or the turn any host may take."""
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
                    ':' || COALESCE(
                        CASE WHEN NEW.state IN ('succeeded', 'failed', 'cancelled') THEN (
                            SELECT queued_turn.id
                            FROM agent_jobs queued_turn
                            WHERE queued_turn.thread_id = NEW.thread_id
                              AND queued_turn.state = 'queued'
                            ORDER BY queued_turn.turn_no
                            LIMIT 1
                        ) END,
                        NEW.id
                    )
                )
            );
            RETURN NULL;
        END;
        $$
        """
    )


def downgrade() -> None:
    """Name a retained group's host, and nothing else, again (0092's function)."""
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
