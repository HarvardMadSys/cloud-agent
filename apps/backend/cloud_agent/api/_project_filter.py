"""The owner's project filter on conversation lists: one repository, or none."""

from __future__ import annotations

from typing import Annotated

from fastapi import Query

from cloud_agent.api.errors import typed_error

TemporaryFilter = Annotated[
    bool,
    Query(description="Only temporary workspaces: the conversations without a repository."),
]


def require_single_project_filter(repo: str | None, temporary: bool) -> None:
    """Refuse a filter naming a repository and the temporary workspaces at once."""
    if repo is not None and temporary:
        raise typed_error(
            422,
            "invalid_request",
            "repo and temporary cannot be combined: a temporary workspace has no repository.",
        )
