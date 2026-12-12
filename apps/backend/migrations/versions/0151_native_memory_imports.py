"""Import the notes an agent's CLI keeps in its sandbox as durable memory.

Claude Code keeps notes of its own in a chat's sandbox, its auto memory. At
the end of each settled turn of a chat with a repository whose owner turned
importing on, the control plane now imports each note as a memory of that
repository (``docs/agents/specs/2026-12-12-sandbox-memory-import.md``):

- ``agent_memory_settings.native_import`` is that switch, per owner and
  repository: off until the owner turns it on, and never on for the user
  scope (``repo = ''``), which takes no notes.
- ``agent_memories.origin`` accepts ``native`` beside ``agent`` and
  ``manual``: a memory made from such a note.
- ``agent_native_memory_imports`` records each text imported into a
  repository's memory, by the SHA-256 of its comparison key, with the note's
  name, the memory it became (``NULL`` once that memory is deleted), when it
  was imported and when a turn last sent it. A text recorded there is never
  imported again, so what the owner did to its memory stands; the newest
  record under a note's name finds the memory a changed note replaces, and a
  repository keeps the records its sandboxes sent most recently.

Replacing the ``CHECK`` takes the memory table's ``ACCESS EXCLUSIVE`` lock and
reads the table once to validate it. A scope keeps 30 active memories and
archives for 90 days, so the table stays small, but agents and owners write
it, so the revision waits at most ``lock_timeout`` (five seconds) for the lock:
a long transaction fails the migration, which rolls back with nothing changed
and can be applied again. The new column has a constant default, so adding it
rewrites no row; its ``CHECK`` reads the settings table, one row per scope an
owner switched, once under that table's lock, which every claim's memory read
waits for. The control plane this release replaces writes neither the new
origin, the new column nor the new table, so it serves on this revision until
its replacement does.

The downgrade drops the records and the switch, and makes every imported
memory one an agent saved, which it is: the memories stay.

Revision ID: 0151_native_memory_imports
Revises: 0150_mcp_catalog_entry_rows
"""

from __future__ import annotations

from alembic import op

revision = "0151_native_memory_imports"
down_revision = "0150_mcp_catalog_entry_rows"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def _replace_origin_check(origins: str) -> None:
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        f"""
        ALTER TABLE agent_memories
            DROP CONSTRAINT ck_agent_memories_origin,
            ADD CONSTRAINT ck_agent_memories_origin CHECK (origin IN ({origins}))
        """
    )


def upgrade() -> None:
    """Accept imported memories, and record each text imported into a repository's memory."""
    _replace_origin_check("'agent', 'manual', 'native'")
    op.execute(
        """
        ALTER TABLE agent_memory_settings
            ADD COLUMN native_import BOOLEAN NOT NULL DEFAULT FALSE,
            ADD CONSTRAINT ck_agent_memory_settings_native_import
                CHECK (NOT native_import OR repo <> '')
        """
    )
    op.execute(
        """
        CREATE TABLE agent_native_memory_imports (
            user_id TEXT NOT NULL,
            repo TEXT NOT NULL CHECK (repo ~ '[^[:space:]]'),
            content_digest TEXT NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
            runtime TEXT NOT NULL CHECK (runtime ~ '^[a-z][a-z0-9-]{0,31}$'),
            name TEXT NOT NULL CHECK (char_length(name) BETWEEN 1 AND 128),
            memory_id TEXT REFERENCES agent_memories (id) ON DELETE SET NULL,
            imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, repo, content_digest)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_agent_native_memory_imports_name
            ON agent_native_memory_imports (user_id, repo, runtime, name, imported_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX idx_agent_native_memory_imports_memory
            ON agent_native_memory_imports (memory_id) WHERE memory_id IS NOT NULL
        """
    )


def downgrade() -> None:
    """Drop the records and the switch, and make imported memories ones an agent saved."""
    op.execute("DROP TABLE agent_native_memory_imports")
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_memory_settings
            DROP CONSTRAINT ck_agent_memory_settings_native_import,
            DROP COLUMN native_import
        """
    )
    op.execute("UPDATE agent_memories SET origin = 'agent' WHERE origin = 'native'")
    _replace_origin_check("'agent', 'manual'")
