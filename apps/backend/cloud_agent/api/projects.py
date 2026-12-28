"""Named multi-repository project CRUD endpoints."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol

from fastapi import APIRouter, Depends, Path, Query

from cloud_agent.api._environment_route_policy import EnvironmentSensitiveRoute
from cloud_agent.api._job_views import _iso
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_agent_app_credentials, get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.application.residency import close_released_residencies
from cloud_agent.domain.conversation_refusals import SelectedSessionForking
from cloud_agent.domain.projects import (
    PROJECT_ID_PATTERN,
    ProjectConflict,
    ProjectInvalid,
    ProjectNameTaken,
    ProjectNotFound,
    ResolvedProjectRepository,
    resolve_project_repositories,
)
from cloud_agent.environments.environments import (
    EnvironmentConflict,
    EnvironmentEncryptionError,
)
from cloud_agent.schemas.projects import (
    NamedProjectCreateRequest,
    NamedProjectDeleteResponse,
    NamedProjectListResponse,
    NamedProjectResponse,
    NamedProjectUpdateRequest,
    ProjectEnvironmentEnvelope,
    ProjectRepositoryInput,
    ProjectRepositoryView,
    SaveProjectEnvironmentRequest,
)
from cloud_agent.source_control.entitlement import (
    RepoNotAllowed,
    RepoRenamed,
    require_entitled_repo,
    require_repositories,
)
from cloud_agent_shared.environment import EnvironmentInputError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.ports import HostPoolRepository, ProjectRepository, SourceControlRepository
    from cloud_agent.ports.environments import EnvironmentConfigurationRepository


router = APIRouter(prefix="/v1/agent", tags=["projects"], route_class=EnvironmentSensitiveRoute)


class _ProjectsStorage(Protocol):
    environments: EnvironmentConfigurationRepository
    host_pool: HostPoolRepository
    projects: ProjectRepository
    source_control: SourceControlRepository


def _project_response(row: dict[str, Any]) -> NamedProjectResponse:
    return NamedProjectResponse(
        id=row["id"],
        name=row["name"],
        revision=row["revision"],
        repositories=[
            ProjectRepositoryView(
                repo=item["repo"],
                mount_path=item["mount_path"],
                ordinal=int(item.get("ordinal", idx)),
            )
            for idx, item in enumerate(row.get("repositories") or [])
        ],
        task_count=int(row.get("task_count") or 0),
        active_count=int(row.get("active_count") or 0),
        last_activity_at=_iso(row.get("last_activity_at")),
        created_at=_iso(row.get("created_at")),
        updated_at=_iso(row.get("updated_at")),
    )


async def _validate_and_entitle(
    entries: Sequence[ProjectRepositoryInput],
    *,
    user_id: str,
    store: _ProjectsStorage,
    app_credentials: Any | None,
    already_bound: frozenset[str] = frozenset(),
) -> list[ResolvedProjectRepository]:
    try:
        resolved = resolve_project_repositories(
            [(entry.repo, entry.mount_path) for entry in entries]
        )
    except ProjectInvalid as exc:
        raise typed_error(422, "invalid_project", str(exc)) from exc
    try:
        await require_repositories(
            [item.repo for item in resolved if item.repo.casefold() not in already_bound],
            lambda repo: require_entitled_repo(
                repo,
                user_id,
                store=store.source_control,
                app_credentials=app_credentials,
            ),
        )
    except RepoRenamed as exc:
        detail = f"{exc.repo!r} is now {exc.name!r} on GitHub. Choose it under that name."
        raise typed_error(403, "repo_not_allowed", detail) from exc
    except RepoNotAllowed as exc:
        raise typed_error(403, "repo_not_allowed", str(exc)) from exc
    return resolved


@router.get("/named-projects", response_model=NamedProjectListResponse)
async def list_named_projects(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ProjectsStorage | None = Depends(get_storage),
) -> NamedProjectListResponse:
    """List the caller's active named multi-repository projects."""
    project_store = require_store(store)
    rows = await project_store.projects.list_named_projects(user_id=user["user_id"])
    return NamedProjectListResponse(projects=[_project_response(row) for row in rows])


@router.post("/named-projects", response_model=NamedProjectResponse, status_code=201)
async def create_named_project(
    body: NamedProjectCreateRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ProjectsStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> NamedProjectResponse:
    """Create a named multi-repository project after verifying access to every repository."""
    project_store = require_store(store)
    resolved = await _validate_and_entitle(
        body.repositories,
        user_id=user["user_id"],
        store=project_store,
        app_credentials=app_credentials,
    )
    try:
        created = await project_store.projects.create_named_project(
            user_id=user["user_id"],
            name=body.name,
            repositories=resolved,
        )
    except ProjectInvalid as exc:
        raise typed_error(422, "invalid_project", str(exc)) from exc
    except ProjectNameTaken as exc:
        raise typed_error(409, "project_name_taken", str(exc)) from exc
    return _project_response(created)


@router.get("/named-projects/{project_id}", response_model=NamedProjectResponse)
async def get_named_project(
    project_id: str = Path(..., pattern=PROJECT_ID_PATTERN),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ProjectsStorage | None = Depends(get_storage),
) -> NamedProjectResponse:
    """Read one owned named project."""
    project_store = require_store(store)
    found = await project_store.projects.get_named_project(
        user_id=user["user_id"], project_id=project_id
    )
    if found is None:
        raise typed_error(404, "project_not_found", "Project not found.")
    return _project_response(found)


@router.patch("/named-projects/{project_id}", response_model=NamedProjectResponse)
async def update_named_project(
    body: NamedProjectUpdateRequest,
    project_id: str = Path(..., pattern=PROJECT_ID_PATTERN),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ProjectsStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> NamedProjectResponse:
    """Update a named project's name and repository bindings for future conversations."""
    project_store = require_store(store)
    existing = await project_store.projects.get_named_project(
        user_id=user["user_id"], project_id=project_id
    )
    if existing is None:
        raise typed_error(404, "project_not_found", "Project not found.")
    resolved = await _validate_and_entitle(
        body.repositories,
        user_id=user["user_id"],
        store=project_store,
        app_credentials=app_credentials,
    )
    try:
        updated = await project_store.projects.update_named_project(
            user_id=user["user_id"],
            project_id=project_id,
            expected_revision=body.revision,
            name=body.name,
            repositories=resolved,
        )
    except ProjectNotFound as exc:
        raise typed_error(404, "project_not_found", str(exc)) from exc
    except ProjectNameTaken as exc:
        raise typed_error(409, "project_name_taken", str(exc)) from exc
    except ProjectConflict as exc:
        raise typed_error(409, "project_conflict", str(exc)) from exc
    except ProjectInvalid as exc:
        raise typed_error(422, "invalid_project", str(exc)) from exc
    return _project_response(updated)


@router.delete("/named-projects/{project_id}", response_model=NamedProjectDeleteResponse)
async def delete_named_project(
    project_id: str = Path(..., pattern=PROJECT_ID_PATTERN),
    conversations: Literal["keep", "archive", "delete"] = Query("keep"),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ProjectsStorage | None = Depends(get_storage),
) -> NamedProjectDeleteResponse:
    """Soft-delete a named project and optionally archive or delete its conversations."""
    project_store = require_store(store)
    try:
        outcome = await project_store.projects.delete_named_project(
            user_id=user["user_id"],
            project_id=project_id,
            conversations_action=conversations,
        )
    except ProjectNotFound as exc:
        raise typed_error(404, "project_not_found", str(exc)) from exc
    except SelectedSessionForking as exc:
        raise typed_error(
            409,
            "fork_in_progress",
            "A conversation in this project is being forked. Wait for the fork to finish.",
        ) from exc
    await close_released_residencies(
        project_store.host_pool,
        outcome.get("released_residencies") or [],
        outcome.get("stopping_turns") or [],
    )
    return NamedProjectDeleteResponse(
        project_id=outcome["project_id"],
        conversations_action=outcome["conversations_action"],
        affected_conversations=outcome["affected_conversations"],
    )


@router.get(
    "/named-projects/{project_id}/environment",
    response_model=ProjectEnvironmentEnvelope,
)
async def get_named_project_environment(
    project_id: str = Path(..., pattern=PROJECT_ID_PATTERN),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ProjectsStorage | None = Depends(get_storage),
) -> ProjectEnvironmentEnvelope:
    """Read a Named Project's built-in 1:1 environment and inherited Global Variables."""
    project_store = require_store(store)
    try:
        payload = await project_store.environments.get_project_environment(
            user["user_id"], project_id
        )
    except ProjectNotFound as exc:
        raise typed_error(404, "project_not_found", str(exc)) from exc
    except EnvironmentEncryptionError as exc:
        raise typed_error(503, "encryption_unavailable", str(exc)) from exc
    return ProjectEnvironmentEnvelope.model_validate(payload)


@router.put(
    "/named-projects/{project_id}/environment",
    response_model=ProjectEnvironmentEnvelope,
)
async def save_named_project_environment(
    body: SaveProjectEnvironmentRequest,
    project_id: str = Path(..., pattern=PROJECT_ID_PATTERN),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ProjectsStorage | None = Depends(get_storage),
) -> ProjectEnvironmentEnvelope:
    """Create or publish a new revision of a Named Project's built-in 1:1 environment."""
    project_store = require_store(store)
    document = {
        "setup_script": body.setup_script,
        "start_script": body.start_script,
        "verify_script": body.verify_script,
        "update_script": body.update_script,
        "actions": [a.model_dump(mode="json") for a in body.actions],
    }
    edits = [v.model_dump(mode="json") for v in body.variables]
    try:
        payload = await project_store.environments.save_project_environment(
            user["user_id"],
            project_id,
            revision=body.revision,
            document=document,
            edits=edits,
        )
    except ProjectNotFound as exc:
        raise typed_error(404, "project_not_found", str(exc)) from exc
    except EnvironmentConflict as exc:
        raise typed_error(409, "environment_conflict", str(exc)) from exc
    except EnvironmentInputError as exc:
        raise typed_error(422, "invalid_environment", str(exc)) from exc
    except EnvironmentEncryptionError as exc:
        raise typed_error(503, "encryption_unavailable", str(exc)) from exc
    return ProjectEnvironmentEnvelope.model_validate(payload)
