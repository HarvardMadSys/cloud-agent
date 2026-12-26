"""Schemas for named multi-repository projects and frozen thread repository views."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent.domain.projects import (
    MAX_PROJECT_NAME_LENGTH,
    MAX_PROJECT_REPOSITORIES,
    MOUNT_PATH_PATTERN,
    PROJECT_ID_PATTERN,
)
from cloud_agent.domain.source_control import REPO_PATTERN
from cloud_agent.schemas.environments import (  # noqa: TC001 — Pydantic resolves annotations at runtime.
    GlobalEnvironmentView,
    SavedVariableView,
)
from cloud_agent_shared.environment import (
    EnvironmentAction,
    EnvironmentInputError,
    EnvironmentScripts,
    VariableEdit,
)
from cloud_agent_shared.storable_fields import INTEGER_MAX


class ProjectRepositoryInput(BaseModel):
    """One repository to bind to a named project, with an optional directory alias."""

    model_config = ConfigDict(extra="forbid", strict=True)

    repo: str = Field(..., pattern=REPO_PATTERN, max_length=140)
    mount_path: str | None = Field(None, pattern=MOUNT_PATH_PATTERN, max_length=140)


class ProjectRepositoryView(BaseModel):
    """One bound repository in a named project."""

    repo: str
    mount_path: str
    ordinal: int = 0


class ThreadRepositoryView(BaseModel):
    """One frozen repository snapshot on a conversation."""

    repo: str
    mount_path: str
    base_sha: str | None = None
    ordinal: int = 0


class NamedProjectCreateRequest(BaseModel):
    """Create an owner-scoped named multi-repository project."""

    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(..., min_length=1, max_length=MAX_PROJECT_NAME_LENGTH)
    repositories: list[ProjectRepositoryInput] = Field(
        ..., min_length=1, max_length=MAX_PROJECT_REPOSITORIES
    )


class NamedProjectUpdateRequest(BaseModel):
    """Update a named project's name and repository list at a reviewed revision."""

    model_config = ConfigDict(extra="forbid", strict=True)

    revision: int = Field(..., ge=1, le=INTEGER_MAX)
    name: str = Field(..., min_length=1, max_length=MAX_PROJECT_NAME_LENGTH)
    repositories: list[ProjectRepositoryInput] = Field(
        ..., min_length=1, max_length=MAX_PROJECT_REPOSITORIES
    )


class NamedProjectResponse(BaseModel):
    """One named project as returned to its owner."""

    id: str = Field(..., pattern=PROJECT_ID_PATTERN)
    name: str
    revision: int
    repositories: list[ProjectRepositoryView]
    task_count: int = 0
    active_count: int = 0
    last_activity_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class NamedProjectListResponse(BaseModel):
    """The caller's active named projects."""

    projects: list[NamedProjectResponse]


class NamedProjectDeleteResponse(BaseModel):
    """Outcome of soft-deleting a named project."""

    project_id: str
    conversations_action: Literal["keep", "archive", "delete"]
    affected_conversations: int = 0


class SaveProjectEnvironmentRequest(EnvironmentScripts):
    """Publish all scripts, actions, and variable edits for a Named Project's built-in environment."""

    revision: int = Field(0, ge=0, le=INTEGER_MAX)
    variables: list[VariableEdit] = Field(default_factory=list, max_length=200, repr=False)

    @model_validator(mode="after")
    def distinct_action_names(self) -> SaveProjectEnvironmentRequest:
        """Refuse saving two actions under the same name."""
        numbers: dict[str, int] = {}
        for number, action in enumerate(self.actions, start=1):
            name = action.name.strip().lower()
            if name in numbers:
                raise EnvironmentInputError(
                    f"Actions {numbers[name]} and {number} have the same name; "
                    "give each action a name of its own"
                )
            numbers[name] = number
        return self


class ProjectEnvironmentView(BaseModel):
    """A Named Project's built-in 1:1 environment (`id` is null until first saved)."""

    id: str | None = None
    repo: None = None
    project_id: str
    name: str
    revision: int = 0
    setup_script: str = ""
    start_script: str = ""
    verify_script: str = ""
    update_script: str = ""
    actions: list[EnvironmentAction] = Field(default_factory=list)
    can_edit: bool = True
    archived: bool = False
    updated_at: Any | None = None
    variables: list[SavedVariableView] = Field(default_factory=list)


class ProjectEnvironmentEnvelope(BaseModel):
    """A Named Project's built-in environment paired with inherited Global Variables."""

    environment: ProjectEnvironmentView
    globals: GlobalEnvironmentView
