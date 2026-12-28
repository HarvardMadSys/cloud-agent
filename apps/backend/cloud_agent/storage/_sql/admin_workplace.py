"""Where a conversation works, as the administration shows it and filters by it."""

from __future__ import annotations

#: The repository of thread ``t``, or its project's name and repositories. Without either, the chat
#: is a temporary workspace.
ADMIN_WORKPLACE_SQL = """
    LEFT(t.repo, 256) AS repo,
    CASE WHEN t.project_id IS NOT NULL
         THEN (SELECT LEFT(p.name, 256) FROM agent_projects p WHERE p.id = t.project_id)
    END AS project_name,
    ARRAY(SELECT LEFT(tr.repo, 256) FROM agent_thread_repositories tr
          WHERE t.project_id IS NOT NULL AND tr.thread_id = t.id
          ORDER BY tr.ordinal) AS project_repositories
"""


def works_in_sql(parameter: str) -> str:
    """SQL: whether thread ``t`` works in the repository ``parameter``, alone or in a project."""
    return (
        f"({parameter}::text IS NULL OR t.repo = {parameter} OR EXISTS ("
        "SELECT 1 FROM agent_thread_repositories tr "
        f"WHERE t.project_id IS NOT NULL AND tr.thread_id = t.id AND tr.repo = {parameter}))"
    )
