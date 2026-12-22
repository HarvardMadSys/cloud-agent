"""Record which account owns a host, and which machine a conversation runs on.

The first slice of user-owned machines (#476), off until an administrator turns
on **Personal machines (pilot)**:

- ``agent_runner_hosts.owner_user_id``: the account that owns the machine, or
  ``NULL`` for a host of the managed pool. Enrollment copies it from the
  token, and enrolling the name again with another owner's token, or with none,
  is refused, so it never changes.
- ``agent_host_enroll_tokens.owner_user_id``: whose machine the token enrolls,
  ``NULL`` for the managed pool.
- ``agent_threads.personal_host``: the owner's machine a conversation runs on,
  or ``NULL`` for the managed pool. Written once, when the conversation is
  created (a Fork copies its source's), and never changed.

A claim checks them: a managed host takes only conversations with no machine,
and a personal machine only its owner's conversations that name it.

Every existing row reads ``NULL``, so every host stays in the managed pool and
every conversation runs there, as before. Adding a nullable column changes
only the catalog, but each ``ALTER`` needs its table's ``ACCESS EXCLUSIVE``
lock, which heartbeats and turn writes contend for. The revision waits at most
``lock_timeout`` (five seconds) for each and otherwise fails with nothing
changed; apply it again. The control plane this release replaces never reads
the columns, so it serves on this revision until its replacement does.

The downgrade drops the three columns: every host and conversation is in the
managed pool again.

Revision ID: 0167_personal_machine_owner
Revises: 0166_disconnected_mcp_secrets
"""

from __future__ import annotations

from alembic import op

revision = "0167_personal_machine_owner"
down_revision = "0166_disconnected_mcp_secrets"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add the owner of a host and of a token, and a conversation's machine."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_runner_hosts ADD COLUMN owner_user_id TEXT")
    op.execute("ALTER TABLE agent_host_enroll_tokens ADD COLUMN owner_user_id TEXT")
    op.execute("ALTER TABLE agent_threads ADD COLUMN personal_host TEXT")


def downgrade() -> None:
    """Put every host and conversation back in the managed pool."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("ALTER TABLE agent_threads DROP COLUMN personal_host")
    op.execute("ALTER TABLE agent_host_enroll_tokens DROP COLUMN owner_user_id")
    op.execute("ALTER TABLE agent_runner_hosts DROP COLUMN owner_user_id")
