"""Owner-only durable memories, one row each, for the user or one repository."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import error_detail, typed_error
from cloud_agent.domain.projects import PROJECT_ID_PATTERN, ProjectNotFound
from cloud_agent.memory.agent_memory import (
    MEMORY_CONTENT_LIMIT,
    AgentMemoryConflict,
    AgentMemoryExists,
    AgentMemoryFull,
    AgentMemoryInvalid,
    AgentMemoryNotFound,
    AgentMemoryScopeView,
    AgentMemoryView,
    normalize_memory,
)
from cloud_agent_shared.storable_fields import DbBigint

if TYPE_CHECKING:
    from cloud_agent.ports.agent_memory import AgentMemoryRepository


_INVALID_MESSAGE = "Memory must be one lasting rule of at most 240 characters, without credentials."


def _invalid_detail(exc: AgentMemoryInvalid) -> dict[str, Any]:
    return error_detail("memory_invalid", str(exc), reason=exc.reason)


class _MemoryValidationRoute(SensitiveRoute):
    """Keep rejected memory text out of request-validation error responses."""

    def validation_response(self, exc: Exception) -> JSONResponse:
        """Answer with the memory's typed reason, or a fixed message, instead of the errors."""
        assert isinstance(exc, RequestValidationError)
        errors = exc.errors()
        detail: Any = "Check the required memory fields and values."
        if errors and all(tuple(error["loc"]) == ("body", "content") for error in errors):
            detail = error_detail("memory_invalid", _INVALID_MESSAGE)
            if errors[0]["type"] == "string_too_long":
                detail = _invalid_detail(AgentMemoryInvalid("length"))
        return JSONResponse(status_code=422, content={"detail": detail})


router = APIRouter(
    prefix="/v1/agent/memories", tags=["agent-memory"], route_class=_MemoryValidationRoute
)

_REPO = Query(None, min_length=1, max_length=140, pattern=r"\S")
_PROJECT_ID = Query(None, pattern=PROJECT_ID_PATTERN, max_length=64)


class _MemoryStorage(Protocol):
    agent_memory: AgentMemoryRepository


class _ScopeBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repo: str | None = Field(min_length=1, max_length=140, pattern=r"\S")
    project_id: str | None = Field(None, pattern=PROJECT_ID_PATTERN, max_length=64)

    @model_validator(mode="after")
    def _single_scope_target(self) -> _ScopeBody:
        if self.repo is not None and self.project_id is not None:
            raise ValueError("repo and project_id cannot both be set")
        return self


class AddMemory(_ScopeBody):
    """A memory the owner writes; ``repo`` and ``project_id`` are null for all projects."""

    content: str = Field(min_length=1, max_length=MEMORY_CONTENT_LIMIT)


class UpdateMemory(AddMemory):
    """New text and scope for a memory, at the version the owner examined."""

    expected_version: DbBigint = Field(ge=0)


class MemoryVersion(BaseModel):
    """The version the owner examined before removing, restoring or approving a memory."""

    model_config = ConfigDict(extra="forbid", strict=True)
    expected_version: DbBigint = Field(ge=0)


def _check_query_scope(repo: str | None, project_id: str | None) -> None:
    if repo is not None and project_id is not None:
        raise typed_error(422, "invalid_request", "Pass at most one of repo or project_id.")


def _content(content: str) -> str:
    try:
        return normalize_memory(content, by_owner=True)
    except ValueError as exc:
        raise _failure(exc) from None


def _failure(exc: ValueError | ProjectNotFound) -> HTTPException:
    """Answer with a typed reason and fixed text; never echo memory or submitted content."""
    if isinstance(exc, ProjectNotFound):
        return typed_error(404, "project_not_found", "Project not found.")
    if isinstance(exc, AgentMemoryNotFound):
        return typed_error(404, "memory_not_found", "Memory not found.")
    if isinstance(exc, AgentMemoryConflict):
        return typed_error(409, "memory_changed", "Memory changed. Refresh and try again.")
    if isinstance(exc, AgentMemoryExists):
        return typed_error(409, "memory_exists", "This rule is already saved here.")
    if isinstance(exc, AgentMemoryFull):
        return typed_error(
            409,
            "memory_scope_full",
            "This scope is full of memories you wrote. Remove one before adding another.",
        )
    if isinstance(exc, AgentMemoryInvalid):
        return HTTPException(422, _invalid_detail(exc))
    return typed_error(422, "memory_invalid", _INVALID_MESSAGE)


@router.get("", response_model=AgentMemoryScopeView)
async def list_memories(
    repo: str | None = _REPO,
    project_id: str | None = _PROJECT_ID,
    archive_cursor: str | None = Query(None, max_length=256),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> AgentMemoryScopeView:
    """Read the owner's memories for every project, one repository, or one Named Project."""
    _check_query_scope(repo, project_id)
    repository = require_store(store).agent_memory
    kwargs: dict[str, Any] = {}
    if project_id is not None:
        kwargs["project_id"] = project_id
    if archive_cursor is not None:
        kwargs["archive_cursor"] = archive_cursor
    try:
        values = await repository.list_memories(user["user_id"], repo, **kwargs)
    except ValueError:
        raise HTTPException(422, "Invalid archive cursor") from None
    return AgentMemoryScopeView.model_validate(values)


class MemorySetting(_ScopeBody):
    """Turn one scope's memory on or off; ``repo`` and ``project_id`` are null for all projects."""

    enabled: bool


class NativeImportSetting(BaseModel):
    """Turn importing one repository's or Named Project's sandbox notes into its memory on or off."""

    model_config = ConfigDict(extra="forbid", strict=True)
    repo: str | None = Field(min_length=1, max_length=140, pattern=r"\S")
    project_id: str | None = Field(None, pattern=PROJECT_ID_PATTERN, max_length=64)
    enabled: bool

    @model_validator(mode="after")
    def _require_exactly_one_target(self) -> NativeImportSetting:
        if (self.repo is None) == (self.project_id is None):
            raise ValueError("Pass exactly one of repo or project_id")
        return self


class MemoryNamedProject(BaseModel):
    """One Named Project that can hold project memory."""

    id: str
    name: str


class MemoryProjects(BaseModel):
    """Repositories and Named Projects that can have project memory."""

    projects: list[str]
    named_projects: list[MemoryNamedProject] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


@router.get("/projects", response_model=MemoryProjects)
async def list_memory_projects(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> MemoryProjects:
    """List repositories and Named Projects the owner worked in or keeps memories for."""
    repo_store = require_store(store).agent_memory
    projects = await repo_store.memory_projects(user["user_id"])
    named_fn = getattr(repo_store, "memory_named_projects", None)
    named = await named_fn(user["user_id"]) if callable(named_fn) else []
    return MemoryProjects(
        projects=projects,
        named_projects=[MemoryNamedProject.model_validate(item) for item in named],
    )


@router.put("/settings", response_model=AgentMemoryScopeView)
async def set_memory_enabled(
    body: MemorySetting,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> AgentMemoryScopeView:
    """Turn a scope off to stop showing its memories to tasks and refuse agent writes."""
    kwargs = {"project_id": body.project_id} if body.project_id is not None else {}
    try:
        values = await require_store(store).agent_memory.set_memory_enabled(
            user["user_id"], body.repo, body.enabled, **kwargs
        )
    except ProjectNotFound as exc:
        raise _failure(exc) from None
    return AgentMemoryScopeView.model_validate(values)


@router.put("/settings/native-import", response_model=AgentMemoryScopeView)
async def set_native_import(
    body: NativeImportSetting,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> AgentMemoryScopeView:
    """Import the notes Claude Code keeps in this repository's or project's chats, or stop."""
    kwargs = {"project_id": body.project_id} if body.project_id is not None else {}
    try:
        values = await require_store(store).agent_memory.set_native_import(
            user["user_id"], body.repo, body.enabled, **kwargs
        )
    except ProjectNotFound as exc:
        raise _failure(exc) from None
    return AgentMemoryScopeView.model_validate(values)


@router.post("", response_model=AgentMemoryView, status_code=201)
async def add_memory(
    body: AddMemory,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> AgentMemoryView:
    """Save a memory the owner wrote; it applies from the next task."""
    kwargs = {"project_id": body.project_id} if body.project_id is not None else {}
    try:
        values = await require_store(store).agent_memory.add_memory(
            user["user_id"], body.repo, _content(body.content), **kwargs
        )
    except (ValueError, ProjectNotFound) as exc:
        raise _failure(exc) from None
    return AgentMemoryView.model_validate(values)


@router.patch("/{memory_id}", response_model=AgentMemoryView)
async def update_memory(
    memory_id: str,
    body: UpdateMemory,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> AgentMemoryView:
    """Rewrite or move a memory; the owner's edit makes it manual."""
    kwargs = {"project_id": body.project_id} if body.project_id is not None else {}
    try:
        values = await require_store(store).agent_memory.update_memory(
            user["user_id"],
            memory_id,
            content=_content(body.content),
            repo=body.repo,
            expected_version=body.expected_version,
            **kwargs,
        )
    except (ValueError, ProjectNotFound) as exc:
        raise _failure(exc) from None
    return AgentMemoryView.model_validate(values)


@router.delete("/{memory_id}", status_code=204)
async def delete_memory(
    memory_id: str,
    body: MemoryVersion,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> Response:
    """Delete one memory permanently."""
    try:
        await require_store(store).agent_memory.delete_memory(
            user["user_id"], memory_id, expected_version=body.expected_version
        )
    except ValueError as exc:
        raise _failure(exc) from None
    return Response(status_code=204)


@router.post("/{memory_id}/restore", response_model=AgentMemoryView)
async def restore_memory(
    memory_id: str,
    body: MemoryVersion,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> AgentMemoryView:
    """Make an archived memory active again."""
    try:
        values = await require_store(store).agent_memory.restore_memory(
            user["user_id"], memory_id, expected_version=body.expected_version
        )
    except ValueError as exc:
        raise _failure(exc) from None
    return AgentMemoryView.model_validate(values)


@router.post("/{memory_id}/approve", response_model=AgentMemoryView)
async def approve_memory(
    memory_id: str,
    body: MemoryVersion,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> AgentMemoryView:
    """Approve a memory imported from a sandbox note; tasks receive it from then on."""
    try:
        values = await require_store(store).agent_memory.approve_memory(
            user["user_id"], memory_id, expected_version=body.expected_version
        )
    except ValueError as exc:
        raise _failure(exc) from None
    return AgentMemoryView.model_validate(values)


@router.delete("", status_code=204)
async def clear_memories(
    repo: str | None = _REPO,
    project_id: str | None = _PROJECT_ID,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _MemoryStorage | None = Depends(get_storage),
) -> Response:
    """Delete every memory for every project, one repository, or one Named Project."""
    _check_query_scope(repo, project_id)
    kwargs = {"project_id": project_id} if project_id is not None else {}
    await require_store(store).agent_memory.clear_memories(user["user_id"], repo, **kwargs)
    return Response(status_code=204)
