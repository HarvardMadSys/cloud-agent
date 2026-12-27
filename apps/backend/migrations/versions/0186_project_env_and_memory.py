"""Add built-in 1:1 Named Project environments and independent Project memory scopes.

- ``agent_environments.project_id`` links a Named Project to its built-in 1:1
  environment (mutually exclusive with ``repo`` and ``team_id``). The global
  partial unique index ``agent_environment_globals`` is narrowed to
  ``WHERE repo IS NULL AND project_id IS NULL`` so personal Global Variables
  coexist cleanly with Project environments.
- ``agent_memories.project_id``, ``agent_memory_settings.project_id``, and
  ``agent_native_memory_imports.project_id`` give each Named Project an
  independent 30-memory scope and Claude Code sandbox auto-memory import record
  table without merging single-repository memories.

The columns and constraints are committed before the indexes are built, so an
interrupted build is finished by running the migration again: it puts each
constraint back and builds every index anew.

Revision ID: 0186_project_env_and_memory
Revises: 0185_multi_repo_projects
"""

from __future__ import annotations

from alembic import op

revision = "0186_project_env_and_memory"
down_revision = "0185_multi_repo_projects"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"


def upgrade() -> None:
    """Add project_id scopes to agent_environments and durable memory tables."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_environments
            ADD COLUMN IF NOT EXISTS project_id TEXT,
            DROP CONSTRAINT IF EXISTS fk_agent_environments_project,
            ADD CONSTRAINT fk_agent_environments_project
                FOREIGN KEY (project_id, user_id) REFERENCES agent_projects (id, user_id),
            DROP CONSTRAINT IF EXISTS ck_agent_environments_single_target,
            ADD CONSTRAINT ck_agent_environments_single_target
                CHECK (NOT (repo IS NOT NULL AND project_id IS NOT NULL)),
            DROP CONSTRAINT IF EXISTS ck_agent_environments_team_repository,
            ADD CONSTRAINT ck_agent_environments_team_repository
                CHECK ((team_id IS NULL) OR (repo IS NOT NULL AND project_id IS NULL))
        """
    )

    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_memories
            ADD COLUMN IF NOT EXISTS project_id TEXT,
            DROP CONSTRAINT IF EXISTS fk_agent_memories_project,
            ADD CONSTRAINT fk_agent_memories_project
                FOREIGN KEY (project_id, user_id) REFERENCES agent_projects (id, user_id) ON DELETE CASCADE,
            DROP CONSTRAINT IF EXISTS ck_agent_memories_single_target,
            ADD CONSTRAINT ck_agent_memories_single_target
                CHECK (NOT (repo IS NOT NULL AND project_id IS NOT NULL))
        """
    )

    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_memory_settings
            ADD COLUMN IF NOT EXISTS project_id TEXT NOT NULL DEFAULT '',
            DROP CONSTRAINT IF EXISTS agent_memory_settings_pkey,
            ADD CONSTRAINT agent_memory_settings_pkey PRIMARY KEY (user_id, repo, project_id),
            DROP CONSTRAINT IF EXISTS ck_agent_memory_settings_project,
            ADD CONSTRAINT ck_agent_memory_settings_project
                CHECK (project_id = '' OR project_id ~ '[^[:space:]]'),
            DROP CONSTRAINT IF EXISTS ck_agent_memory_settings_single_target,
            ADD CONSTRAINT ck_agent_memory_settings_single_target
                CHECK (repo = '' OR project_id = ''),
            DROP CONSTRAINT IF EXISTS ck_agent_memory_settings_native_import,
            ADD CONSTRAINT ck_agent_memory_settings_native_import
                CHECK (NOT native_import OR repo <> '' OR project_id <> '')
        """
    )

    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_native_memory_imports
            ALTER COLUMN repo SET DEFAULT '',
            DROP CONSTRAINT IF EXISTS agent_native_memory_imports_repo_check,
            ADD COLUMN IF NOT EXISTS project_id TEXT NOT NULL DEFAULT '',
            DROP CONSTRAINT IF EXISTS agent_native_memory_imports_pkey,
            ADD CONSTRAINT agent_native_memory_imports_pkey
                PRIMARY KEY (user_id, repo, project_id, content_digest),
            DROP CONSTRAINT IF EXISTS ck_agent_native_memory_imports_repo,
            ADD CONSTRAINT ck_agent_native_memory_imports_repo
                CHECK (repo = '' OR repo ~ '[^[:space:]]'),
            DROP CONSTRAINT IF EXISTS ck_agent_native_memory_imports_project,
            ADD CONSTRAINT ck_agent_native_memory_imports_project
                CHECK (project_id = '' OR project_id ~ '[^[:space:]]'),
            DROP CONSTRAINT IF EXISTS ck_agent_native_memory_imports_single_target,
            ADD CONSTRAINT ck_agent_native_memory_imports_single_target
                CHECK ((repo <> '') <> (project_id <> ''))
        """
    )

    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS agent_environment_globals")
        op.execute(
            """
            CREATE UNIQUE INDEX CONCURRENTLY agent_environment_globals
                ON agent_environments (user_id)
                WHERE repo IS NULL AND project_id IS NULL
            """
        )
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS uq_agent_environment_project")
        op.execute(
            """
            CREATE UNIQUE INDEX CONCURRENTLY uq_agent_environment_project
                ON agent_environments (project_id)
                WHERE project_id IS NOT NULL AND archived_at IS NULL
            """
        )
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_environments_project")
        op.execute(
            """
            CREATE INDEX CONCURRENTLY idx_agent_environments_project
                ON agent_environments (project_id, user_id)
                WHERE project_id IS NOT NULL
            """
        )
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_memories_project")
        op.execute(
            """
            CREATE INDEX CONCURRENTLY idx_agent_memories_project
                ON agent_memories (project_id, user_id, status)
                WHERE project_id IS NOT NULL
            """
        )
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_memories_project_archive_page")
        op.execute(
            """
            CREATE INDEX CONCURRENTLY idx_agent_memories_project_archive_page
                ON agent_memories (user_id, project_id, archived_at DESC, id DESC)
                WHERE status = 'archived' AND project_id IS NOT NULL
            """
        )
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_native_memory_imports_project_name")
        op.execute(
            """
            CREATE INDEX CONCURRENTLY idx_agent_native_memory_imports_project_name
                ON agent_native_memory_imports (user_id, project_id, runtime, name, imported_at DESC)
                WHERE project_id <> ''
            """
        )


def downgrade() -> None:
    """Remove project_id environment and memory scopes."""
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_native_memory_imports_project_name")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_memories_project_archive_page")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_memories_project")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_environments_project")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS uq_agent_environment_project")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS agent_environment_globals")

    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DELETE FROM agent_native_memory_imports WHERE project_id <> ''")
    op.execute(
        """
        ALTER TABLE agent_native_memory_imports
            DROP CONSTRAINT ck_agent_native_memory_imports_single_target,
            DROP CONSTRAINT ck_agent_native_memory_imports_project,
            DROP CONSTRAINT ck_agent_native_memory_imports_repo,
            DROP CONSTRAINT agent_native_memory_imports_pkey,
            DROP COLUMN project_id,
            ALTER COLUMN repo DROP DEFAULT,
            ADD CONSTRAINT agent_native_memory_imports_repo_check CHECK (repo ~ '[^[:space:]]'),
            ADD CONSTRAINT agent_native_memory_imports_pkey
                PRIMARY KEY (user_id, repo, content_digest)
        """
    )

    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DELETE FROM agent_memory_settings WHERE project_id <> ''")
    op.execute(
        """
        ALTER TABLE agent_memory_settings
            DROP CONSTRAINT ck_agent_memory_settings_native_import,
            DROP CONSTRAINT ck_agent_memory_settings_single_target,
            DROP CONSTRAINT ck_agent_memory_settings_project,
            DROP CONSTRAINT agent_memory_settings_pkey,
            DROP COLUMN project_id,
            ADD CONSTRAINT agent_memory_settings_pkey PRIMARY KEY (user_id, repo),
            ADD CONSTRAINT ck_agent_memory_settings_native_import
                CHECK (NOT native_import OR repo <> '')
        """
    )

    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DELETE FROM agent_memories WHERE project_id IS NOT NULL")
    op.execute(
        """
        ALTER TABLE agent_memories
            DROP CONSTRAINT ck_agent_memories_single_target,
            DROP CONSTRAINT fk_agent_memories_project,
            DROP COLUMN project_id
        """
    )

    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        UPDATE agent_environment_bindings
        SET environment_version_id = NULL, setup_fingerprint = NULL
        WHERE environment_version_id IN (
            SELECT v.id
            FROM agent_environment_versions v
            JOIN agent_environments e ON e.id = v.environment_id
            WHERE e.project_id IS NOT NULL
        )
        """
    )
    op.execute(
        """
        DELETE FROM agent_environment_version_variables
        WHERE version_id IN (
            SELECT v.id
            FROM agent_environment_versions v
            JOIN agent_environments e ON e.id = v.environment_id
            WHERE e.project_id IS NOT NULL
        )
        """
    )
    op.execute(
        """
        DELETE FROM agent_environment_versions
        WHERE environment_id IN (
            SELECT id FROM agent_environments WHERE project_id IS NOT NULL
        )
        """
    )
    op.execute("DELETE FROM agent_environments WHERE project_id IS NOT NULL")
    op.execute(
        """
        ALTER TABLE agent_environments
            DROP CONSTRAINT ck_agent_environments_team_repository,
            ADD CONSTRAINT ck_agent_environments_team_repository
                CHECK ((team_id IS NULL) OR (repo IS NOT NULL)),
            DROP CONSTRAINT ck_agent_environments_single_target,
            DROP CONSTRAINT fk_agent_environments_project,
            DROP COLUMN project_id
        """
    )

    # With the rest, which holds this small table's lock already: built on its own, an interrupted
    # build would leave a downgrade that cannot be run again.
    op.execute(
        "CREATE UNIQUE INDEX agent_environment_globals "
        "ON agent_environments (user_id) WHERE repo IS NULL"
    )
