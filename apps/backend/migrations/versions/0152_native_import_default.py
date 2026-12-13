"""Import a repository's sandbox notes unless its owner turns that off.

``0151_native_memory_imports`` added ``agent_memory_settings.native_import``,
off until a repository's owner turned it on. The owner chose the reverse: a
repository's notes are imported unless its owner turns the import off
(``docs/agents/specs/2026-12-12-sandbox-memory-import.md``).

- ``native_import`` loses its ``NOT NULL`` and its ``FALSE`` default. ``NULL``
  is a scope whose owner has not chosen, which for a repository imports, and
  ``TRUE`` or ``FALSE`` is the owner's choice. The ``CHECK`` that keeps it off
  for the user scope (``repo = ''``) stays: ``NULL`` passes it, and the user
  scope never imports.
- Every ``FALSE`` becomes ``NULL``, so every repository imports, one whose
  owner turned the import off under the previous revision included: ``FALSE``
  was that revision's default too, and the two cannot be told apart.

Both statements take the settings table's lock, which every claim's memory
read waits for, so the revision waits at most ``lock_timeout`` (five seconds)
for it: a long transaction fails the migration, which rolls back with nothing
changed and can be applied again. Dropping ``NOT NULL`` and the default reads
no row, and the update rewrites the rows that took the previous default, one
per scope an owner switched. The control plane this release replaces reads
``NULL`` as off, so it serves on this revision, importing only where an owner
turned the import on, until its replacement does.

The downgrade makes every ``NULL`` ``FALSE`` again, so a repository imports
only where its owner turned the import on, as before.

Revision ID: 0152_native_import_default
Revises: 0151_native_memory_imports
"""

from __future__ import annotations

from alembic import op

revision = "0152_native_import_default"
down_revision = "0151_native_memory_imports"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Make a repository import its notes until its owner chooses otherwise."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_memory_settings
            ALTER COLUMN native_import DROP NOT NULL,
            ALTER COLUMN native_import DROP DEFAULT
        """
    )
    op.execute("UPDATE agent_memory_settings SET native_import = NULL WHERE native_import IS FALSE")


def downgrade() -> None:
    """Import only where the owner turned the import on, as before."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("UPDATE agent_memory_settings SET native_import = FALSE WHERE native_import IS NULL")
    op.execute(
        """
        ALTER TABLE agent_memory_settings
            ALTER COLUMN native_import SET DEFAULT FALSE,
            ALTER COLUMN native_import SET NOT NULL
        """
    )
