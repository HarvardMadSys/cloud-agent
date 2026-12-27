"""Named multi-repository projects and frozen per-conversation repository snapshots.

An owner can create a named project binding between one and ten repositories,
each mounted into its own safe subdirectory under ``/workspace/<mount_path>``,
and run conversations against that project instead of a single repository or a
temporary workspace (``docs/agents/specs/2026-12-25-multi-repo-projects-design.zh-CN.md``):

- ``agent_projects`` holds the owner's named projects, soft-deleted via
  ``deleted_at`` and optimistic-concurrency checked via ``revision``.
- ``agent_project_repositories`` holds a project's current repository list,
  each entry checked to a single safe directory segment (``mount_path``) and
  kept with the project's owner through a composite foreign key.
- ``agent_threads.project_id`` links a conversation to the project it was
  started in, mutually exclusive with ``agent_threads.repo``; temporary
  workspaces leave both ``NULL``.
- ``agent_thread_repositories`` freezes the project's repositories and mount
  paths when the conversation is created (and copied by Fork), with each
  repository's ``base_sha`` filled in when the first turn checks it out, so
  later edits to the project affect new conversations only.

Every new table carries ``user_id`` so account erasure finds and deletes its
rows, and ``idx_agent_threads_project`` indexes the foreign key on
``agent_threads`` CONCURRENTLY so erasing an account never scans all
conversations. Each table lock waits at most ``lock_timeout`` (five seconds).
Everything before the two indexes is committed before they are built, so an
interrupted build is finished by running the migration again: it keeps what is
there and builds both indexes anew.

Revision ID: 0185_multi_repo_projects
Revises: 0184_residency_ends
"""

from __future__ import annotations

from alembic import op

revision = "0185_multi_repo_projects"
down_revision = "0184_residency_ends"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_MOUNT_CHECK = (
    "mount_path ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,139}$' "
    "AND mount_path NOT IN ('.', '..') "
    "AND lower(mount_path) <> '.git'"
)


def upgrade() -> None:
    """Create named projects, project repositories, and frozen thread repository snapshots."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_projects (
            id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            revision BIGINT DEFAULT 1 NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            deleted_at TIMESTAMPTZ,
            CONSTRAINT agent_projects_pkey PRIMARY KEY (id),
            CONSTRAINT uq_agent_projects_owner UNIQUE (id, user_id),
            CONSTRAINT ck_agent_projects_name CHECK (char_length(btrim(name)) BETWEEN 1 AND 80),
            CONSTRAINT ck_agent_projects_normalized CHECK (normalized_name = lower(btrim(name))),
            CONSTRAINT ck_agent_projects_revision CHECK (revision >= 1)
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_projects_active_name
            ON agent_projects (user_id, normalized_name)
            WHERE deleted_at IS NULL
        """
    )
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS agent_project_repositories (
            project_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            repo TEXT NOT NULL,
            mount_path TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
            CONSTRAINT agent_project_repositories_pkey PRIMARY KEY (project_id, repo),
            CONSTRAINT uq_agent_project_repositories_mount UNIQUE (project_id, mount_path),
            CONSTRAINT uq_agent_project_repositories_ordinal UNIQUE (project_id, ordinal),
            CONSTRAINT fk_agent_project_repositories_project
                FOREIGN KEY (project_id, user_id)
                REFERENCES agent_projects (id, user_id) ON DELETE CASCADE,
            CONSTRAINT ck_agent_project_repositories_repo CHECK (repo ~ '[^[:space:]]'),
            CONSTRAINT ck_agent_project_repositories_ordinal CHECK (ordinal BETWEEN 0 AND 9),
            CONSTRAINT ck_agent_project_repositories_mount CHECK ({_MOUNT_CHECK})
        )
        """
    )
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(
        """
        ALTER TABLE agent_threads
            ADD COLUMN IF NOT EXISTS project_id TEXT,
            DROP CONSTRAINT IF EXISTS fk_agent_threads_project,
            ADD CONSTRAINT fk_agent_threads_project
                FOREIGN KEY (project_id, user_id) REFERENCES agent_projects (id, user_id),
            DROP CONSTRAINT IF EXISTS ck_agent_threads_single_target,
            ADD CONSTRAINT ck_agent_threads_single_target
                CHECK (NOT (repo IS NOT NULL AND project_id IS NOT NULL))
        """
    )
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS agent_thread_repositories (
            thread_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            repo TEXT NOT NULL,
            mount_path TEXT NOT NULL,
            base_sha TEXT,
            ordinal INTEGER NOT NULL,
            CONSTRAINT agent_thread_repositories_pkey PRIMARY KEY (thread_id, repo),
            CONSTRAINT uq_agent_thread_repositories_mount UNIQUE (thread_id, mount_path),
            CONSTRAINT uq_agent_thread_repositories_ordinal UNIQUE (thread_id, ordinal),
            CONSTRAINT fk_agent_thread_repositories_thread
                FOREIGN KEY (thread_id, user_id)
                REFERENCES agent_threads (id, user_id) ON DELETE CASCADE,
            CONSTRAINT ck_agent_thread_repositories_repo CHECK (repo ~ '[^[:space:]]'),
            CONSTRAINT ck_agent_thread_repositories_ordinal CHECK (ordinal BETWEEN 0 AND 9),
            CONSTRAINT ck_agent_thread_repositories_base_sha
                CHECK (base_sha IS NULL OR base_sha ~ '^[0-9a-fA-F]{{7,64}}$'),
            CONSTRAINT ck_agent_thread_repositories_mount CHECK ({_MOUNT_CHECK})
        )
        """
    )
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_threads_project")
        op.execute(
            "CREATE INDEX CONCURRENTLY idx_agent_threads_project "
            "ON agent_threads (project_id) WHERE project_id IS NOT NULL"
        )
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_threads_user_project")
        op.execute(
            "CREATE INDEX CONCURRENTLY idx_agent_threads_user_project "
            "ON agent_threads (user_id, project_id) WHERE project_id IS NOT NULL"
        )


def downgrade() -> None:
    """Drop project snapshots, thread links, and named project tables."""
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_threads_user_project")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_agent_threads_project")
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TABLE IF EXISTS agent_thread_repositories")
    op.execute(
        """
        ALTER TABLE agent_threads
            DROP CONSTRAINT IF EXISTS ck_agent_threads_single_target,
            DROP CONSTRAINT IF EXISTS fk_agent_threads_project,
            DROP COLUMN IF EXISTS project_id
        """
    )
    op.execute("DROP TABLE IF EXISTS agent_project_repositories")
    op.execute("DROP TABLE IF EXISTS agent_projects")
