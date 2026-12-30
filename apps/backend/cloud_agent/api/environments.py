"""Owner environment configuration, isolated tests and workspace operations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api._environment_route_policy import EnvironmentSensitiveRoute
from cloud_agent.api._local_auth import terminal_open_fence
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._parameters import IdempotencyKey  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api._progress_answer import answer_with_progress
from cloud_agent.api._task_ids import TurnOfTask  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api.deps import (
    get_agent_app_credentials,
    get_owner_directory,
    get_storage,
    get_work_signal,
    require_agent_access,
    require_store,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.api.hosts import authenticate_host
from cloud_agent.application.conversation_access import Denied, repository_access, require_allowed
from cloud_agent.application.workspace.chat_terminals import open_terminals
from cloud_agent.application.workspace.chat_workspace import ChatWorkspace, NoWorkspaceHost
from cloud_agent.application.workspace.workspace_repositories import every_repository
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.projects import conversation_repositories
from cloud_agent.domain.source_control import REPO_PATTERN
from cloud_agent.environments.environments import (
    EnvironmentAccessRevoked,
    EnvironmentForbidden,
    EnvironmentNotFound,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_commands import (
    open_terminal,
    prepare_environment,
    terminal_output,
)
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.schemas.environments import (
    EnvironmentActionRunView,
    EnvironmentDefault,
    EnvironmentImportPreview,
    EnvironmentList,
    EnvironmentPreparationReceipt,
    EnvironmentRunView,
    EnvironmentVersions,
    EnvironmentView,
    GlobalEnvironmentView,
    RuntimeRefreshed,
    ScriptSuggestions,
    SnapshotQueued,
    StartSkipped,
    WorkspaceEnvironmentView,
    described,
)
from cloud_agent.source_control.entitlement import (
    RepoAccessUnavailable,
    RepoRenamed,
    RepoWithheld,
)
from cloud_agent.workers.work_signal import WorkSignal  # noqa: TC001 — FastAPI resolves it.
from cloud_agent_shared.contract.call import NoFields, Unread
from cloud_agent_shared.contract.manager_environment import (
    READ_PREPARATION,
    EnvironmentStatusRequest,
    PreparedSteps,
    StartOutcome,
)
from cloud_agent_shared.contract.manager_terminals import CLOSE_TERMINAL
from cloud_agent_shared.environment import (
    MAX_IMPORT_BYTES,
    MIN_SECRET_CHARS,
    EnvironmentInputError,
    EnvironmentScripts,
    EnvironmentVariable,
    VariableEdit,
    environment_payload,
    parse_env,
)
from cloud_agent_shared.storable_fields import DbBigint
from cloud_agent_shared.storable_text import storable_json

if TYPE_CHECKING:
    from cloud_agent.application.models.model_connection_check import ReportProgress
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient


logger = get_logger(__name__)


class _HostRoute(EnvironmentSensitiveRoute, HostBodyLimitRoute):
    """A route hosts call: the host body ceiling first, as no edge limit applies to their tunnel."""


router = APIRouter(prefix="/v1", tags=["environments"], route_class=EnvironmentSensitiveRoute)
# Included into ``router`` at the end of this module.
_host_router = APIRouter(route_class=_HostRoute)


class RevisionInput(BaseModel):
    """The immutable revision reviewed before a write."""

    model_config = ConfigDict(extra="forbid", strict=True)
    revision: DbBigint = Field(ge=0)


class SaveEnvironment(EnvironmentScripts):
    """Publish all scripts and explicit variable edits atomically."""

    name: str = Field(min_length=1, max_length=80)
    repo: str | None = Field(None, pattern=REPO_PATTERN, max_length=140)
    revision: DbBigint = Field(ge=0)
    variables: list[VariableEdit] = Field(default_factory=list, max_length=200, repr=False)
    #: Creates the environment for this team; ignored when saving an existing one.
    team_id: str | None = Field(None, min_length=1, max_length=80)

    @model_validator(mode="after")
    def distinct_action_names(self) -> SaveEnvironment:
        """Refuse saving two actions that a task's panel would show under one name."""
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


class GlobalInput(RevisionInput):
    """Modify personal variables without enabling global scripts."""

    variables: list[VariableEdit] = Field(default_factory=list, max_length=200, repr=False)


class CopyInput(RevisionInput):
    """Copy a reviewed environment to an entitled repository."""

    repo: str = Field(pattern=REPO_PATTERN, max_length=140)
    name: str = Field(min_length=1, max_length=80)
    #: Copies into this team; omitted copies to yourself.
    team_id: str | None = Field(None, min_length=1, max_length=80)


class RestoreInput(RevisionInput):
    """Restore one historical version as a new current revision."""

    source_revision: DbBigint = Field(gt=0)


class DefaultInput(RevisionInput):
    """A repository default choice; null selects the platform base."""

    environment_id: str | None = Field(None, max_length=80)


class ImportInput(RevisionInput):
    """An owner-reviewed dotenv batch, reparsed on commit."""

    environment_id: str | None = Field(None, max_length=80)
    global_revision: DbBigint | None = Field(None, ge=0)
    text: str = Field(max_length=MAX_IMPORT_BYTES, repr=False)
    ordinary_names: list[str] = Field(default_factory=list, max_length=100)


class TestInput(BaseModel):
    """Fixed inputs to a disposable preparation test."""

    model_config = ConfigDict(extra="forbid", strict=True)
    environment_id: str = Field(max_length=80)
    environment_revision: DbBigint = Field(ge=1)
    global_revision: DbBigint = Field(ge=0)
    ref: str | None = Field(None, max_length=255)


class SuggestInput(BaseModel):
    """Read lockfile facts without executing repository code."""

    model_config = ConfigDict(extra="forbid", strict=True)
    repo: str = Field(pattern=REPO_PATTERN, max_length=140)
    ref: str | None = Field(None, max_length=255)


class ClaimTestInput(BaseModel):
    """The claiming host process's attestation."""

    model_config = ConfigDict(extra="forbid", strict=True)
    attestation: dict[str, Any] = Field(default_factory=dict)


class TestUpdate(BaseModel):
    """Bounded execution results under a matching host lease."""

    model_config = ConfigDict(extra="forbid", strict=True)
    generation: DbBigint = Field(ge=1)
    state: Literal["running", "succeeded", "failed", "cancelled"] = "running"
    steps: list[dict[str, Any]] = Field(default_factory=list, max_length=3, repr=False)
    detail: str = Field(default="", max_length=1000, repr=False)
    image_digest: str | None = Field(None, max_length=512)
    cleanup_complete: bool = False
    snapshot: dict[str, Any] | None = Field(None, repr=False)

    @model_validator(mode="before")
    @classmethod
    def _storable(cls, data: Any) -> Any:
        """Replace what Postgres cannot store in what the scripts printed.

        A host stops a test whose report is refused.
        """
        return storable_json(data)


def _snapshots(store: Any) -> Any:
    """The snapshot records, or ``None`` where this deployment's store has none."""
    return getattr(store, "environment_snapshots", None)


async def _entitled(store: Any, user_id: str, repo: str, credentials: Any) -> None:
    await _all_entitled(store, user_id, [repo], credentials)


async def _all_entitled(
    store: Any, user_id: str, repos: list[str], credentials: Any, *, project: str | None = None
) -> None:
    access = await repository_access(
        repos,
        user_id,
        store=store,
        app_credentials=credentials,
        project=project,
    )
    if isinstance(access, Denied):
        told = isinstance(access.reason, RepoRenamed | RepoWithheld)
        raise HTTPException(
            403, str(access.reason) if told else "Repository is not available to this owner"
        )
    require_allowed(access)


async def _job_entitled(store: Any, user_id: str, job: JobRow, credentials: Any) -> None:
    """Recheck the owner's access to the job's repository, or to each of its project's."""
    await _all_entitled(
        store,
        user_id,
        conversation_repositories(job),
        credentials,
        project=job.get("project_name"),
    )


@router.get("/environments", response_model=described(EnvironmentList))
async def list_environments(
    repo: str | None = Query(None, pattern=REPO_PATTERN),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """List owned repository configurations, their default selection and snapshot."""
    store = require_store(store)
    environments = await store.environments.list_environments(user["user_id"], repo)
    snapshots = _snapshots(store)
    snapshots_enabled = snapshots is not None and await snapshots.enabled()
    summaries = (
        await snapshots.summaries(
            user["user_id"],
            await store.environments.current_setup_fingerprints(
                user["user_id"], [e["id"] for e in environments]
            ),
        )
        if snapshots_enabled and environments
        else {}
    )
    return {
        "environments": [{**e, "snapshot": summaries.get(e["id"])} for e in environments],
        "globals": await store.environments.get_global_environment(user["user_id"]),
        "snapshots_enabled": snapshots_enabled,
    }


@router.get("/environments/{environment_id}", response_model=described(EnvironmentView))
async def read_environment(
    environment_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Read configuration with write-only Secret fields."""
    return await require_store(store).environments.get_environment(user["user_id"], environment_id)


async def _save(
    body: SaveEnvironment,
    environment_id: str | None,
    user: dict[str, Any],
    store: Any,
    credentials: Any,
) -> dict[str, Any]:
    if body.repo is None:
        raise HTTPException(422, "Choose a repository for this environment")
    await _entitled(store, user["user_id"], body.repo, credentials)
    return await store.environments.save_environment(
        user["user_id"],
        repo=body.repo,
        name=body.name,
        environment_id=environment_id,
        revision=body.revision,
        document=body.model_dump(
            mode="json",
            include={"setup_script", "start_script", "verify_script", "update_script", "actions"},
        ),
        edits=[v.model_dump() for v in body.variables],
        team_id=body.team_id if environment_id is None else None,
    )


@router.post("/environments", status_code=201, response_model=described(EnvironmentView))
async def create_environment(
    body: SaveEnvironment,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Create a reusable environment before its first task runs."""
    return await _save(body, None, user, require_store(store), credentials)


@router.patch("/environments/{environment_id}", response_model=described(EnvironmentView))
async def save_environment(
    environment_id: str,
    body: SaveEnvironment,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Publish a new version without changing any bound workspace."""
    return await _save(body, environment_id, user, require_store(store), credentials)


@router.delete("/environments/{environment_id}", status_code=204)
async def delete_environment(
    environment_id: str,
    revision: Annotated[DbBigint, Query(ge=1)],
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> Response:
    """Archive an environment and clear every default that names it."""
    store = require_store(store)
    team = await _team_environment(store, user["user_id"], environment_id)
    await store.environments.archive_environment(user["user_id"], environment_id, revision)
    if (snapshots := _snapshots(store)) is not None:
        await snapshots.discard(user["user_id"], environment_id, team=team)
    return Response(status_code=204)


async def _team_environment(store: Any, user_id: str, environment_id: str) -> bool:
    """Whether ``environment_id`` is a team's; for one, refuse anyone who may not change it."""
    environment = await store.environments.get_environment(user_id, environment_id)
    if environment.get("team") is None:
        return False
    if not environment.get("can_edit"):
        raise EnvironmentForbidden("Only the team's owner and admins can change its environments")
    return True


class RebuildInput(BaseModel):
    """Which branch's head to build the installation snapshot from."""

    model_config = ConfigDict(extra="forbid", strict=True)
    ref: str | None = Field(None, min_length=1, max_length=255)


@router.post(
    "/environments/{environment_id}/snapshot",
    status_code=202,
    response_model=described(SnapshotQueued),
)
async def rebuild_snapshot(
    environment_id: str,
    body: RebuildInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Queue a fresh installation snapshot of the environment as it is now."""
    store = require_store(store)
    snapshots = _snapshots(store)
    if snapshots is None or not await snapshots.enabled():
        raise HTTPException(409, "Snapshots need automatic sandbox snapshots to be enabled")
    team = await _team_environment(store, user["user_id"], environment_id)
    binding_id, repo = await store.environments.bind_current_environment(
        user["user_id"], environment_id
    )
    await _entitled(store, user["user_id"], repo, credentials)
    from cloud_agent.environments.environment_source import resolve_test_commit

    sha = await resolve_test_commit(repo, body.ref, credentials)
    await snapshots.discard(user["user_id"], environment_id, team=team)
    snapshot_id = await snapshots.queue_prebuild(
        user_id=user["user_id"], binding_id=binding_id, repo=repo, base_sha=sha, requested=True
    )
    if snapshot_id is None:
        raise HTTPException(409, "This environment has no installation script to snapshot")
    return {"snapshot_id": snapshot_id, "base_sha": sha}


@router.delete("/environments/{environment_id}/snapshot", status_code=204)
async def delete_snapshot(
    environment_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> Response:
    """Delete an environment's installation snapshots; new tasks install in full."""
    store = require_store(store)
    team = await _team_environment(store, user["user_id"], environment_id)
    if (snapshots := _snapshots(store)) is not None:
        await snapshots.discard(user["user_id"], environment_id, team=team)
    return Response(status_code=204)


@router.get("/environment-globals", response_model=described(GlobalEnvironmentView))
async def read_globals(
    user: dict[str, Any] = Depends(require_agent_owner), store: Any = Depends(get_storage)
) -> dict[str, Any]:
    """Read personally scoped global variable metadata."""
    return await require_store(store).environments.get_global_environment(user["user_id"])


@router.patch("/environment-globals", response_model=described(EnvironmentView))
async def save_globals(
    body: GlobalInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Publish global edits after checking every active merged environment."""
    return await require_store(store).environments.save_environment(
        user["user_id"],
        repo=None,
        name="Global",
        environment_id=None,
        revision=body.revision,
        document=EnvironmentScripts().model_dump(),
        edits=[v.model_dump() for v in body.variables],
    )


@router.put("/environment-default", response_model=described(EnvironmentDefault))
async def set_default(
    body: DefaultInput,
    repo: str = Query(pattern=REPO_PATTERN),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Set an owned environment as this repository's default."""
    store = require_store(store)
    await _entitled(store, user["user_id"], repo, credentials)
    return await store.environments.set_environment_default(
        user["user_id"], repo, body.environment_id, body.revision
    )


@router.post("/environments/{environment_id}/copy", response_model=described(EnvironmentView))
async def copy_environment(
    environment_id: str,
    body: CopyInput,
    idempotency_key: IdempotencyKey | None = Header(None, max_length=128),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Copy scripts and encrypted variables to yourself or, as an editor, to a team."""
    store = require_store(store)
    await _entitled(store, user["user_id"], body.repo, credentials)
    return await store.environments.copy_environment(
        user["user_id"],
        environment_id,
        repo=body.repo,
        name=body.name,
        revision=body.revision,
        idempotency_key=idempotency_key,
        team_id=body.team_id,
    )


@router.get(
    "/environments/{environment_id}/versions", response_model=described(EnvironmentVersions)
)
async def environment_versions(
    environment_id: str,
    before: DbBigint | None = Query(None, ge=1),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Read paginated immutable history without secret values."""
    return {
        "versions": await require_store(store).environments.list_environment_versions(
            user["user_id"], environment_id, before
        )
    }


@router.post("/environments/{environment_id}/restore", response_model=described(EnvironmentView))
async def restore_environment(
    environment_id: str,
    body: RestoreInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Restore reviewed history as a new CAS-checked version."""
    return await require_store(store).environments.restore_environment(
        user["user_id"],
        environment_id,
        revision=body.revision,
        source_revision=body.source_revision,
    )


@router.get("/environment-globals/versions", response_model=described(EnvironmentVersions))
async def global_versions(
    before: DbBigint | None = Query(None, ge=1),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Read historical personal global variables."""
    repository = require_store(store).environments
    current = await repository.get_global_environment(user["user_id"])
    return {
        "versions": await repository.list_environment_versions(
            user["user_id"], current["id"], before
        )
        if current["id"]
        else []
    }


@router.post("/environment-globals/restore", response_model=described(EnvironmentView))
async def restore_globals(
    body: RestoreInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Restore a global version after validating all dependent environments."""
    repository = require_store(store).environments
    current = await repository.get_global_environment(user["user_id"])
    if not current["id"]:
        raise EnvironmentNotFound("Global configuration not found")
    return await repository.restore_environment(
        user["user_id"], current["id"], revision=body.revision, source_revision=body.source_revision
    )


def _imported_variables(body: ImportInput, current: dict[str, Any]) -> list[EnvironmentVariable]:
    """The batch's variables, each keeping the phase it was saved with: a .env names none."""
    phases = {v["name"]: v["phase"] for v in current["variables"]}
    return [
        v.model_copy(update={"phase": phases.get(v.name, v.phase)})
        for v in parse_env(body.text, ordinary_names=body.ordinary_names)
    ]


@router.post("/environment-import/preview", response_model=described(EnvironmentImportPreview))
async def preview_import(
    body: ImportInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Parse input atomically without returning submitted values."""
    repository = require_store(store).environments
    global_view = await repository.get_global_environment(user["user_id"])
    current = (
        await repository.get_environment(user["user_id"], body.environment_id)
        if body.environment_id
        else global_view
    )
    names = {v["name"] for v in current["variables"]}
    return {
        "revision": current["revision"],
        "global_revision": global_view["revision"],
        "variables": [
            {
                "name": v.name,
                "secret": v.secret,
                "secret_allowed": not v.value or len(v.value.strip()) >= MIN_SECRET_CHARS,
                "phase": v.phase,
                "operation": "replace" if v.name in names else "add",
            }
            for v in _imported_variables(body, current)
        ],
    }


@router.post("/environment-import", response_model=described(EnvironmentView))
async def import_variables(
    body: ImportInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Reparse and publish the complete batch at its reviewed revision."""
    repository = require_store(store).environments
    current = (
        await repository.get_environment(user["user_id"], body.environment_id)
        if body.environment_id
        else await repository.get_global_environment(user["user_id"])
    )
    if current["repo"]:
        await _entitled(store, user["user_id"], current["repo"], credentials)
    return await repository.save_environment(
        user["user_id"],
        repo=current["repo"],
        name=current["name"],
        environment_id=current["id"],
        revision=body.revision,
        document={
            k: current.get(k, "")
            for k in ("setup_script", "start_script", "verify_script", "update_script", "actions")
        },
        edits=[
            {**v.model_dump(exclude={"source"}), "operation": "replace"}
            for v in _imported_variables(body, current)
        ],
        expected_global_revision=body.global_revision,
        project_id=current.get("project_id"),
    )


@router.post("/environment-runs", status_code=201, response_model=described(EnvironmentRunView))
async def test_environment(
    body: TestInput,
    idempotency_key: IdempotencyKey | None = Header(None, max_length=128),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Queue a disposable test without minting any inference credentials."""
    store = require_store(store)
    selection = {
        "environment_id": body.environment_id,
        "environment_id_provided": True,
        "environment_revision": body.environment_revision,
        "global_revision": body.global_revision,
    }
    if idempotency_key:
        existing = await store.environments.find_environment_run(
            user["user_id"], idempotency_key, selection, body.ref
        )
        if existing is not None:
            return existing
    env = await store.environments.get_environment(user["user_id"], body.environment_id)
    repo = env["repo"]
    if not repo:
        raise HTTPException(422, "Choose a repository environment to test")
    await _entitled(store, user["user_id"], repo, credentials)
    from cloud_agent.environments.environment_source import resolve_test_commit

    sha = await resolve_test_commit(repo, body.ref, credentials)
    return await store.environments.create_environment_run(
        user["user_id"],
        repo=repo,
        base_sha=sha,
        selection=selection,
        key=idempotency_key,
        ref=body.ref,
    )


@router.get("/environment-runs/{run_id}", response_model=described(EnvironmentRunView))
async def read_run(
    run_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Read progress and bounded redacted output for an owned test."""
    return await require_store(store).environments.get_environment_run(user["user_id"], run_id)


@router.post("/environment-runs/{run_id}/cancel", response_model=described(EnvironmentRunView))
async def cancel_test(
    run_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Cancel queued or active tests idempotently."""
    return await require_store(store).environments.cancel_environment_run(user["user_id"], run_id)


@_host_router.get("/agent/worker/environment-runs/orphans")
async def orphan_tests(
    host: dict[str, Any] = Depends(authenticate_host), store: Any = Depends(get_storage)
) -> dict[str, Any]:
    """Name only this enrolled host's expired resources for cleanup."""
    return {"runs": await require_store(store).environments.list_environment_orphans(host["host"])}


_CLAIM_UNAVAILABLE = "Environment credentials or repository access are unavailable"


async def _return_claim(store: Any, run: dict[str, Any], host: str, exc: Exception) -> None:
    """End a claimed run that was refused. One nobody could decide on goes back to the queue."""
    detail = _CLAIM_UNAVAILABLE
    refused = isinstance(
        exc, EnvironmentAccessRevoked | EnvironmentForbidden | EnvironmentNotFound
    ) or (isinstance(exc, HTTPException) and exc.status_code < 500)
    if isinstance(exc, HTTPException):
        detail = str(exc.detail)
    elif refused or isinstance(exc, Unavailable):
        detail = str(exc)
    if not refused:
        # Credentials that could not be had have been logged under this name from the start.
        error_type = "HTTPException" if type(exc) is Unavailable else type(exc).__name__
        logger.warning(
            "environment run could not be prepared at its claim",
            extra={
                "event": "environment_run_claim_unavailable",
                "run_id": run["id"],
                "claims": run["lease_generation"],
                "error_type": error_type,
            },
        )
        if await store.environments.requeue_environment_run(
            run["id"], host, run["lease_generation"]
        ):
            return
    await store.environments.fail_environment_preflight(
        run["id"], host, run["lease_generation"], detail=detail
    )
    if (snapshots := _snapshots(store)) is not None:
        await snapshots.fail_capture(run_id=run["id"], detail=detail)


@_host_router.post("/agent/worker/environment-runs/claim")
async def claim_environment_test(
    body: ClaimTestInput,
    host: dict[str, Any] = Depends(authenticate_host),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
    owners: Any = Depends(get_owner_directory),
    signal: WorkSignal | None = Depends(get_work_signal),
) -> dict[str, Any] | None:
    """Hand an enrolled host a test or prebuild lease."""
    store = require_store(store)
    run = await store.environments.claim_environment_run(
        host["host"], host["credential_hash"], body.attestation
    )
    if signal is not None:
        signal.environment_claim_answered(
            host["host"], claimed=None if run is None else str(run["id"])
        )
    if run is None:
        return None
    try:
        await require_agent_access(owners, run["user_id"])
        await _entitled(store, run["user_id"], run["repo"], credentials)
        bound = await store.environments.get_environment_binding(run["user_id"], run["binding_id"])
        from cloud_agent.environments.environment_source import read_repository_token

        clone_token = await read_repository_token(run["repo"], credentials)
        snapshots = _snapshots(store)
        snapshot = (
            await snapshots.capture_target(run, host["host"]) if snapshots is not None else None
        )
    except Exception as exc:
        await _return_claim(store, run, host["host"], exc)
        raise HTTPException(503, _CLAIM_UNAVAILABLE) from None
    if run.get("purpose") == "prebuild" and snapshot is None:
        # Its snapshot was deleted after the claim query chose it.
        await store.environments.fail_environment_preflight(
            run["id"],
            host["host"],
            run["lease_generation"],
            detail="The installation snapshot was deleted",
        )
        return None
    return {
        **run,
        "environment": environment_payload(bound),
        "clone_token": clone_token,
        "snapshot": snapshot,
    }


@_host_router.post("/agent/worker/environment-runs/{run_id}")
async def report_test(
    run_id: str,
    body: TestUpdate,
    host: dict[str, Any] = Depends(authenticate_host),
    store: Any = Depends(get_storage),
) -> dict[str, bool]:
    """Renew or finish only this host's currently fenced test run."""
    store = require_store(store)
    snapshots = _snapshots(store)
    if body.snapshot is not None:
        if snapshots is None:
            raise HTTPException(409, "Snapshot receipt does not match this run")
        # Recorded while the lease is still live, before the final update ends it.
        recorded = await snapshots.record_capture(
            run_id=run_id, host=host["host"], generation=body.generation, receipt=body.snapshot
        )
        if not recorded:
            raise HTTPException(409, "Snapshot receipt does not match this run")
    accepted = await store.environments.update_environment_run(
        run_id, host["host"], body.generation, body.model_dump(exclude={"generation", "snapshot"})
    )
    if not accepted:
        raise HTTPException(409, "Environment test was cancelled or its lease was lost")
    if body.state in {"failed", "cancelled"} and snapshots is not None:
        await snapshots.fail_capture(run_id=run_id, detail=body.detail or "Snapshot build failed")
    if body.state == "succeeded" and snapshots is not None:
        await snapshots.queue_after_test(run_id)
    return {"accepted": True}


@_host_router.get("/agent/worker/environment-snapshots/deletions")
async def snapshot_deletions(
    host: dict[str, Any] = Depends(authenticate_host), store: Any = Depends(get_storage)
) -> dict[str, Any]:
    """Snapshot objects this host should delete from S3, those waiting longest first."""
    snapshots = _snapshots(require_store(store))
    return {"snapshots": await snapshots.deletions(host["host"]) if snapshots is not None else []}


class LocalSnapshotImages(BaseModel):
    """The snapshot images one host holds, by snapshot id."""

    model_config = ConfigDict(extra="forbid", strict=True)
    snapshot_ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(max_length=500)


@_host_router.post("/agent/worker/environment-snapshots/retired")
async def retired_snapshot_images(
    body: LocalSnapshotImages,
    host: dict[str, Any] = Depends(authenticate_host),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Which of this host's snapshot images belong to retired snapshots."""
    _ = host
    snapshots = _snapshots(require_store(store))
    if snapshots is None or not body.snapshot_ids:
        return {"snapshots": []}
    return {"snapshots": await snapshots.retired_images(body.snapshot_ids)}


@_host_router.post("/agent/worker/environment-snapshots/{snapshot_id}/deleted", status_code=204)
async def snapshot_deleted(
    snapshot_id: str,
    host: dict[str, Any] = Depends(authenticate_host),
    store: Any = Depends(get_storage),
) -> Response:
    """Record that this host deleted a snapshot's stored object it was handed."""
    if (snapshots := _snapshots(require_store(store))) is not None and not (
        await snapshots.confirm_deleted(snapshot_id, host["host"])
    ):
        raise typed_error(
            409, "snapshot_deletion_not_held", "This host does not hold that snapshot's deletion."
        )
    return Response(status_code=204)


@router.post("/environment-script-suggestions", response_model=described(ScriptSuggestions))
async def suggest_script(
    body: SuggestInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Suggest reviewed lockfile commands without executing source code."""
    await _entitled(require_store(store), user["user_id"], body.repo, credentials)
    from cloud_agent.environments.environment_source import script_suggestions

    return await script_suggestions(body.repo, body.ref, credentials)


@router.get("/tasks/{task_id}/environment", response_model=described(WorkspaceEnvironmentView))
async def workspace_environment(
    job_id: TurnOfTask,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
) -> dict[str, Any]:
    """Show the workspace's fixed versions and preparation history."""
    from cloud_agent.api._owner_auth import _owned_job

    store = require_store(store)
    job = await _owned_job(store, job_id, user)
    view = await store.environments.workspace_environment_view(
        user["user_id"], str(job["thread_id"])
    )
    if view.get("binding_id") and view.get("required"):
        from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_job

        broker = await sandbox_manager_for_job(store.host_pool, job_id)
        if broker is not None:
            try:
                receipt = await _preparation_status(
                    broker, str(job["thread_id"]), view["binding_id"], PreparedSteps
                )
                if receipt.binding_id == view["binding_id"]:
                    steps = receipt.model_dump(exclude_unset=True).get("steps", [])
                    view["steps"] = await store.environments.redact_environment_steps(
                        user["user_id"], view["binding_id"], steps
                    )
            except SandboxManagerError:
                pass
    return view


async def _preparation_status[Part: BaseModel](
    host: SandboxManagerClient, workspace_id: str, binding_id: str, reading: type[Part]
) -> Part:
    """What the host's receipt says of the environment's scripts."""
    asked = EnvironmentStatusRequest.model_construct(binding_id=binding_id)
    return await host.send(READ_PREPARATION, asked, reading=reading, workspace_id=workspace_id)


async def _close_terminal(host: SandboxManagerClient, workspace_id: str, terminal_id: str) -> None:
    await host.send(
        CLOSE_TERMINAL,
        NoFields(),
        reading=Unread,
        workspace_id=workspace_id,
        terminal_id=terminal_id,
    )


#: Why an action's command was not started.
_RunRefused = (HTTPException, EnvironmentAccessRevoked, Refused, Unavailable, SandboxManagerError)


async def _action_context(
    user: dict[str, Any],
    store: Any,
    run: dict[str, Any],
    credentials: Any,
    *,
    recheck_team_access: bool = True,
) -> tuple[JobRow, Any]:
    from cloud_agent.api._owner_auth import _owned_job

    job_id = run.get("job_id")
    if not job_id:
        raise HTTPException(409, "Action workspace has no current job")
    job = await _owned_job(store, job_id, user)
    workspace = await open_terminals(
        job,
        user,
        store=store,
        app_credentials=credentials,
        recheck_entitlement=False,
        recheck_team_access=recheck_team_access,
    )
    return job, workspace.host


@router.post(
    "/tasks/{task_id}/environment/actions/{action_id}/runs",
    response_model=described(EnvironmentActionRunView),
)
async def start_action(
    job_id: TurnOfTask,
    action_id: str,
    # ``= Header(...)`` would drop what the type itself requires.
    idempotency_key: Annotated[IdempotencyKey, Header(max_length=128)],
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Execute a saved command through the retained owner's PTY mechanism.

    A refusal that proves the command did not start is the run's result: ``failed``, with the
    reason as its output. While the command may still start or be running, the run stays
    ``starting``, and the same key asks for it again. A read of the run settles it.
    """
    from cloud_agent.api._owner_auth import _owned_job

    store = require_store(store)
    job = await _owned_job(store, job_id, user)
    if not job.get("environment_binding_id"):
        raise HTTPException(409, "This workspace has no reusable environment actions")
    run = await store.environments.create_environment_action_run(
        user["user_id"],
        str(job["thread_id"]),
        job["environment_binding_id"],
        action_id,
        idempotency_key,
    )
    created = run.pop("created", False)
    if run["state"] != "starting":
        return run
    try:
        job = await _owned_job(store, job_id, user)
        workspace = await open_terminals(
            job, user, store=store, app_credentials=credentials, require_ready=True
        )
    except RepoAccessUnavailable:
        # GitHub gave no answer, so nothing is refused: the same key asks again.
        raise
    except _RunRefused as exc:
        # An earlier request with this key may have started the command.
        if not created:
            raise
        return await store.environments.update_environment_action_run(
            user["user_id"], run["id"], _refused_action_result(exc)
        )
    bound = await store.environments.get_environment_binding(user["user_id"], run["binding_id"])
    broker = workspace.host
    try:
        async with terminal_open_fence(
            store, str(user["user_id"]), broker, str(job["thread_id"])
        ) as opened:
            terminal = await open_terminal(
                broker,
                str(job["thread_id"]),
                rows=24,
                cols=100,
                environment=bound,
                action_id=action_id,
                run_id=run["id"],
            )
            opened["terminal"] = terminal
    except _RunRefused as exc:
        result = await _result_after_refusal(
            broker,
            str(job["thread_id"]),
            run["id"],
            exc,
            created=created,
            opened="terminal" in opened,
        )
        return await store.environments.update_environment_action_run(
            user["user_id"], run["id"], result
        )
    updated = await store.environments.update_environment_action_run(
        user["user_id"], run["id"], {"terminal_id": terminal["id"], **_action_result(terminal)}
    )
    if updated["terminal_id"] != terminal["id"]:
        # Stopped while the host was still preparing: nothing tracks this terminal, so end it
        # here.
        try:
            await _close_terminal(broker, str(job["thread_id"]), terminal["id"])
        except SandboxManagerError as exc:
            if exc.status_code != 404:
                raise
    return updated


def _refused_action_result(exc: Exception) -> dict[str, Any]:
    """The result of a run whose command was never started, with the reason as its output."""
    reason = exc.detail if isinstance(exc, HTTPException) else str(exc)
    return {"state": "failed", "output": str(reason or "The action could not be started.")}


async def _result_after_refusal(
    broker: Any,
    thread_id: str,
    run_id: str,
    refusal: Exception,
    *,
    created: bool,
    opened: bool,
) -> dict[str, Any]:
    """What is known of a run whose start was refused, or ``refusal`` again when it may go on.

    ``created`` is false for a repeat of the request. The first one may be starting the command, so
    only what the host says settles that run.
    """
    if not isinstance(refusal, SandboxManagerError):
        # The fence's: before the request was sent, or for a terminal that it ended itself.
        if created and not opened:
            return _refused_action_result(refusal)
        raise refusal
    if created and (not refusal.sent or refusal.credential_refused):
        return _refused_action_result(refusal)
    if not refusal.answered:
        raise refusal
    # The host records a run before its command can start, and reads that record as ``unknown``
    # until the command runs. While a request may still be under way, neither that nor a missing
    # record settles the run. So it is when a gateway answered in the host's place, and when the
    # host opened the terminal and only its answer is unreadable.
    gateway = refusal.status_code == 504 or (refusal.status_code >= 500 and not refusal.explained)
    undecided = gateway or refusal.unreadable or not created
    try:
        result = _action_result(await terminal_output(broker, thread_id, "term_" + run_id))
    except SandboxManagerError as exc:
        if exc.status_code != 404 or undecided:
            raise refusal from exc
        return _refused_action_result(refusal)
    if result["state"] == "unknown" and undecided:
        raise refusal
    return result


def _action_result(terminal: dict[str, Any]) -> dict[str, Any]:
    state = terminal.get("state", "running")
    if state == "exited":
        state = "succeeded" if terminal.get("exit_code") == 0 else "failed"
    return {
        "state": state,
        "exit_code": terminal.get("exit_code"),
        "output": str(terminal.get("output") or ""),
    }


def _missing_action_result() -> dict[str, Any]:
    return {
        "state": "unknown",
        "exit_code": None,
        "output": "Execution result is unavailable. This run will not be replayed; review external effects before starting a new run.",
    }


@router.get("/environment-action-runs/{run_id}", response_model=described(EnvironmentActionRunView))
async def action_status(
    run_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Read live terminal state and bounded masked output for an operation."""
    store = require_store(store)
    run = await store.environments.get_environment_action_run(user["user_id"], run_id)
    if run["state"] in {"succeeded", "failed", "closed", "cancelled", "stopped", "unknown"}:
        return run
    job, broker = await _action_context(user, store, run, credentials)
    terminal_id = run["terminal_id"] or "term_" + run["id"]
    try:
        terminal = await terminal_output(broker, str(job["thread_id"]), terminal_id)
        update = _action_result(terminal)
    except SandboxManagerError as exc:
        if exc.status_code != 404:
            raise
        # A starting HTTP request can still be in flight.
        if run["state"] == "starting" and run.get("updated_at"):
            from datetime import UTC, datetime

            if (datetime.now(UTC) - run["updated_at"]).total_seconds() < 1200:
                return run
        update = _missing_action_result()
    run = await store.environments.update_environment_action_run(user["user_id"], run_id, update)
    return {**run, "job_id": job["id"]}


@router.post(
    "/environment-action-runs/{run_id}/stop", response_model=described(EnvironmentActionRunView)
)
async def stop_action(
    run_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Stop this operation's terminal without touching other group processes."""
    store = require_store(store)
    run = await store.environments.get_environment_action_run(user["user_id"], run_id)
    if run["state"] in {"succeeded", "failed", "closed", "cancelled", "stopped", "unknown"}:
        return run
    # As closing a terminal is, stopping is still allowed once the member has left the team.
    job, broker = await _action_context(user, store, run, credentials, recheck_team_access=False)
    update: dict[str, Any] = {"state": "stopped"}
    terminal_id = run["terminal_id"] or "term_" + run["id"]
    try:
        output = await terminal_output(broker, str(job["thread_id"]), terminal_id)
        update["output"] = output.get("output", "")
        update["exit_code"] = output.get("exit_code")
        if output.get("state") in {"exited", "unknown", "failed"}:
            update = _action_result(output)
    except SandboxManagerError as exc:
        # The command is stopped below, whatever can be read of it.
        if exc.status_code == 404:
            update = _missing_action_result()
        elif not exc.unreadable:
            raise
    try:
        await _close_terminal(broker, str(job["thread_id"]), terminal_id)
    except SandboxManagerError as exc:
        if exc.status_code != 404:
            raise
    return await store.environments.update_environment_action_run(user["user_id"], run_id, update)


@router.post(
    "/tasks/{task_id}/environment/retry",
    response_model=EnvironmentPreparationReceipt,
    responses={
        200: {
            "description": (
                "What the host answered. A client that accepts `text/event-stream` is sent, once "
                'the host is asked, a `progress` event `{"state": "preparing"}`, and then one '
                "`answer` event with the `status` and `body` of the answer."
            ),
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def retry_preparation(
    job_id: TurnOfTask,
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> EnvironmentPreparationReceipt | Response:
    """Retry failed preparation using the same workspace binding.

    The scripts run before the answer, which can take minutes.
    """
    from cloud_agent.api._owner_auth import _owned_job

    store = require_store(store)
    job = await _owned_job(store, job_id, user)
    await _job_entitled(store, user["user_id"], job, credentials)
    if not job.get("environment_binding_id"):
        raise HTTPException(409, "Workspace has no environment binding")
    try:
        workspace = await ChatWorkspace.at_host(job, every_repository(job), store)
    except NoWorkspaceHost as exc:
        raise HTTPException(503, "Workspace host is unavailable") from exc
    bound = await store.environments.get_environment_binding(
        user["user_id"], job["environment_binding_id"]
    )

    async def prepare(report: ReportProgress | None) -> EnvironmentPreparationReceipt:
        if report is not None:
            report({"state": "preparing"})
        receipt = await prepare_environment(workspace.host, str(job["thread_id"]), bound)
        await store.environments.record_environment_preparation(
            user["user_id"], str(job["thread_id"]), receipt
        )
        return EnvironmentPreparationReceipt(receipt)

    # A proxy in front may give up a request that is not answered within a minute or two.
    return await answer_with_progress(request, prepare)


class RuntimeRefreshInput(BaseModel):
    """Compare-and-swap the current runtime selection."""

    model_config = ConfigDict(extra="forbid")
    runtime_revision: DbBigint = Field(ge=0)


@router.post("/tasks/{task_id}/environment/runtime", response_model=described(RuntimeRefreshed))
async def refresh_runtime_environment(
    job_id: TurnOfTask,
    body: RuntimeRefreshInput,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Select latest runtime variables explicitly for subsequent turns."""
    from cloud_agent.api._owner_auth import _owned_job

    store = require_store(store)
    job = await _owned_job(store, job_id, user)
    await _job_entitled(store, user["user_id"], job, credentials)
    if not job.get("environment_binding_id"):
        raise HTTPException(409, "Workspace has no environment binding")
    return await store.environments.refresh_runtime_environment(
        user["user_id"], job["environment_binding_id"], body.runtime_revision
    )


@router.post("/tasks/{task_id}/environment/skip-start", response_model=described(StartSkipped))
async def skip_environment_start(
    job_id: TurnOfTask,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Any = Depends(get_storage),
    credentials: Any = Depends(get_agent_app_credentials),
) -> dict[str, Any]:
    """Allow one next turn to proceed after an explicitly acknowledged start failure."""
    from cloud_agent.api._owner_auth import _owned_job
    from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_job

    store = require_store(store)
    job = await _owned_job(store, job_id, user)
    await _job_entitled(store, user["user_id"], job, credentials)
    binding_id = job.get("environment_binding_id")
    if not binding_id:
        raise HTTPException(409, "Workspace has no environment binding")
    broker = await sandbox_manager_for_job(store.host_pool, job_id)
    if broker is None:
        raise HTTPException(503, "Workspace host is unavailable")
    receipt = await _preparation_status(broker, str(job["thread_id"]), binding_id, StartOutcome)
    if not receipt.setup_done or not any(
        step.phase == "start" and step.state == "failed" for step in receipt.steps
    ):
        raise HTTPException(
            409, "Only a failed startup after successful installation may be skipped"
        )
    await store.environments.request_skip_environment_start(user["user_id"], binding_id, job_id)
    return {"skip_start_next_turn": True}


router.include_router(_host_router)
