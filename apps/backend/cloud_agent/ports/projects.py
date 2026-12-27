"""Port: named multi-repository projects and frozen thread repository snapshots."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.projects import ResolvedProjectRepository

ProjectConversationsAction = Literal["keep", "archive", "delete"]


class ProjectRepository(Protocol):
    """Persistence for owner-scoped named projects and thread repository snapshots."""

    async def list_named_projects(self, *, user_id: str) -> list[dict[str, Any]]:
        """List the owner's active named projects with their repositories and conversation counts."""
        ...

    async def get_named_project(
        self, *, user_id: str, project_id: str, include_deleted: bool = False
    ) -> dict[str, Any] | None:
        """Read one named project owned by ``user_id``, or ``None`` if absent."""
        ...

    async def create_named_project(
        self,
        *,
        user_id: str,
        name: str,
        repositories: Sequence[ResolvedProjectRepository],
    ) -> dict[str, Any]:
        """Create a named project and its ordered repository rows atomically."""
        ...

    async def update_named_project(
        self,
        *,
        user_id: str,
        project_id: str,
        expected_revision: int,
        name: str,
        repositories: Sequence[ResolvedProjectRepository],
    ) -> dict[str, Any]:
        """Replace a named project's name and repositories under optimistic revision check."""
        ...

    async def delete_named_project(
        self,
        *,
        user_id: str,
        project_id: str,
        conversations_action: ProjectConversationsAction = "keep",
    ) -> dict[str, Any]:
        """Soft-delete a named project and optionally archive or delete its conversations.

        ``affected_conversations`` counts the main ones this archived or deleted.

        Raises:
            ProjectNotFound: The owner has no active project of this id.
            SelectedSessionForking: A conversation to delete is in an unfinished Fork.
        """
        ...

    async def list_thread_repositories(self, *, thread_id: str) -> list[dict[str, Any]]:
        """Return the frozen repositories of ``thread_id`` ordered by ``ordinal``."""
        ...

    async def record_thread_repository_bases(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        repository_bases: Sequence[tuple[str, str]],
    ) -> bool:
        """Fill unset ``base_sha`` values on ``agent_thread_repositories`` under the live attempt fence."""
        ...
