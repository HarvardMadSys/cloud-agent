"""The owner's project filter on conversation lists: one repository, one named project, or none."""

from __future__ import annotations

from typing import Annotated

from fastapi import Query

from cloud_agent.api.errors import typed_error
from cloud_agent.domain.projects import PROJECT_ID_PATTERN

TemporaryFilter = Annotated[
    bool,
    Query(description="Only temporary workspaces: the conversations without a repository."),
]

ProjectIdFilter = Annotated[
    str | None,
    Query(
        pattern=PROJECT_ID_PATTERN,
        max_length=40,
        description="Only conversations in this named multi-repository project.",
    ),
]


def require_single_project_filter(
    repo: str | None, temporary: bool, project_id: str | None = None
) -> None:
    """Refuse a filter naming more than one project target at once."""
    chosen = int(repo is not None) + int(project_id is not None) + int(bool(temporary))
    if chosen > 1:
        raise typed_error(
            422,
            "invalid_request",
            "repo, project_id and temporary cannot be combined.",
        )
