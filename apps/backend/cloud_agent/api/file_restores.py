"""Put a chat's files back to how they were before one of its turns, and back again.

The server decides whether it can be done: it alone knows that nothing uses the files. A request
is recorded before the server is asked, and dropped only when the server said that it changed
nothing. One whose answer never came stays, unfinished, and may be sent again under its id until
another run or restore came after it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

from fastapi import APIRouter, Depends, HTTPException, Query

from cloud_agent.api._owner_auth import _owned_job, require_agent_owner
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api._task_ids import TurnOfTask  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api.deps import get_agent_app_credentials, get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.application.workspace.chat_workspace import (
    ChatWorkspace,
    WorkspaceNotReady,
    host_failure,
    require_files_ready,
    require_workspace_sandbox,
)
from cloud_agent.application.workspace.file_restores import record_ended_restore
from cloud_agent.application.workspace.workspace_repositories import (
    every_repository_open,
    require_every_repository,
)
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.file_restores import UNKNOWN, asked_at, was_given_up
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.schemas.file_restores import (
    ChangedFiles,
    FileChanges,
    FileRestore,
    FileRestoreList,
    FileRestoreRequest,
)
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_files import (
    COMPARE_FILES,
    RESTORE_FILES,
    RestoreRequest,
)
from cloud_agent_shared.contract.manager_workspaces import RUNS_NOT_ENDED
from cloud_agent_shared.shared_protocol import LOST_RUN_CLEANUP_CAPABILITY

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.domain.file_restores import FileRestoreRow
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

router = APIRouter(prefix="/v1", tags=["agent-jobs"], dependencies=[Depends(never_cached)])

#: The restores a chat's page shows.
MOST_LISTED = 50

_EARLIER = "earlier_restore"
_FAILED = "The files could not be compared with their earlier state."
_FAILURES = {
    "unknown_point": "These files are no longer saved.",
    "timed_out": "The files are too many or too large to compare in time.",
    "too_large": "The files are too large to save as they are now, so a restore could not be undone.",
    "no_space": "The sandbox's disk is too full.",
    "not_started": "The sandbox did not answer. Try again.",
    "not_opened": "Nothing was restored: the files could not be made ready for it. Try again.",
    _EARLIER: "An earlier restore had stopped half way. Look at the files and try again.",
}
#: The history's own fault, which says nothing about how far it got.
_UNKNOWN_OUTCOME = "failed"
#: The host refused a request that a later run or restore came before.
_OUTDATED = "outdated"


class _Target(NamedTuple):
    """The saved state to go to, and the turn it is named after."""

    point: str
    thread_id: str
    job_id: str


def _sandbox_id(job: JobRow) -> str | None:
    return (job.get("thread_sandbox") or {}).get("sandbox_id")


async def _target(store: Storage, job: JobRow, reverses: str | None) -> _Target:
    """What the caller asks to go back to, or a refusal."""
    if reverses is None:
        point = job.get("files_point")
        if point is None:
            raise typed_error(409, "files_not_saved", "The files before this turn were not saved.")
        return _Target(point, str(job["thread_id"]), str(job["id"]))
    undone = await store.file_restores.get(
        restore_id=reverses, sandbox_id=str(_sandbox_id(job) or "")
    )
    if undone is None:
        raise typed_error(404, "not_found", "No such restore of this chat's files.")
    if undone["before_point"] is None:
        raise typed_error(409, "files_not_saved", "This restore cannot be undone.")
    return _Target(undone["before_point"], undone["thread_id"], undone["job_id"])


def _refusal(answer: dict[str, Any]) -> HTTPException:
    """The server's reason that it did nothing, as its owner reads it."""
    code = str(answer["error"])
    message = _FAILURES.get(code, _FAILED)
    if code == "not_writable" and answer.get("path"):
        message = (
            f"Nothing was restored: the folder {answer['path']} belongs to another user. Its owner "
            "or an admin has to let its group change it (chmod g+rwx)."
        )
    kind = "files_no_longer_saved" if code == "unknown_point" else "files_not_restored"
    return typed_error(409, kind, message)


def _outdated() -> HTTPException:
    return typed_error(
        409, "restore_outdated", "The files were used since. Restore them again instead."
    )


def _session_lost(job: JobRow) -> bool:
    return (job.get("thread_sandbox") or {}).get("context_status") == "lost"


async def _require_restorable(job: JobRow, store: Storage) -> None:
    """Refuse a restore while the files are not ready, or that the chat's host would do unsafely."""
    await require_files_ready(job, store)
    if _session_lost(job) and not await store.sandbox.host_advertises(
        host=str(job["thread_sandbox"]["host"]), capability=LOST_RUN_CLEANUP_CAPABILITY
    ):
        raise WorkspaceNotReady


def _restore_error(job: JobRow, exc: SandboxManagerError) -> Refused | Unavailable:
    """A server's failure to restore, as the owner reads it."""
    if not exc.refused_with(RUNS_NOT_ENDED) or not _session_lost(job):
        return host_failure(exc)
    # The page shows no run, and the server may not have heard yet that the lost one was given up.
    return Refused(
        "conflict",
        "files_in_use",
        "Nothing was restored: a run on these files has not ended on the server yet. "
        "Try again in a moment.",
    )


def _repeated(row: FileRestoreRow) -> FileRestore:
    """The answer to a request whose restore has ended."""
    if was_given_up(row):
        raise _outdated()
    return _view(row)


def _view(row: FileRestoreRow) -> FileRestore:
    result = row["result"] or {}
    return FileRestore(
        id=row["id"],
        job_id=row["job_id"],
        thread_id=row["thread_id"],
        turn_no=row["turn_no"],
        reverses=row["reverses"],
        requested_at=row["requested_at"],
        finished_at=row["finished_at"],
        unknown=result.get("error") == UNKNOWN,
        complete=row["result"] is not None
        and not result.get("error")
        and not result.get("unequal"),
        reversible=row["before_point"] is not None,
        changes=FileChanges.model_validate(result),
    )


def _parts(changes: FileChanges) -> tuple[ChangedFiles, ...]:
    return changes.returns, changes.changes, changes.goes, changes.left_alone


@router.get("/tasks/{task_id}/files/restore", response_model=FileChanges)
async def preview_file_restore(
    job_id: TurnOfTask,
    reverses: str | None = Query(None, max_length=64, description="A restore to undo instead."),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> FileChanges:
    """What putting the files back to before this turn would change now."""
    job_store: Storage = require_store(store)
    job = await _owned_job(job_store, job_id, user)
    target = await _target(job_store, job, reverses)
    workspace = await ChatWorkspace.open(
        job, user, store=job_store, app_credentials=app_credentials, whole=True
    )
    try:
        answer = await workspace.ask(COMPARE_FILES, NoFields(), point=target.point)
    except SandboxManagerError as exc:
        raise host_failure(exc) from exc
    if answer.get("error"):
        raise _refusal(answer)
    return FileChanges.model_validate(answer)


@router.post("/tasks/{task_id}/files/restore", response_model=FileRestore)
async def restore_files(
    job_id: TurnOfTask,
    body: FileRestoreRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> FileRestore:
    """Put the files back to before this turn, once no agent works on them.

    It covers every change since, those of other chats in the workspace and of its owner included.
    """
    job_store: Storage = require_store(store)
    job = await _owned_job(job_store, job_id, user)
    target = await _target(job_store, job, body.reverses)
    # Before a repeat's answer as well: it names files, also of a repository closed since.
    repositories = await require_every_repository(
        job=job, user=user, store=job_store, app_credentials=app_credentials
    )
    done = await job_store.file_restores.get(
        restore_id=body.request_id, sandbox_id=str(_sandbox_id(job))
    )
    if done is not None and done["finished_at"] is not None and done["point"] == target.point:
        # Whatever uses the files now, and whether their server answers, does not matter to a repeat.
        return _repeated(done)
    require_workspace_sandbox(job)
    workspace = await ChatWorkspace.at_host(job, repositories, job_store)
    await _require_restorable(job, job_store)
    sandbox_id = str(_sandbox_id(job))
    restores = job_store.file_restores
    begun = await restores.begin(
        restore_id=body.request_id,
        sandbox_id=sandbox_id,
        thread_id=target.thread_id,
        job_id=target.job_id,
        reverses=body.reverses,
        point=target.point,
    )
    asked = begun.restore
    if (asked["sandbox_id"], asked["point"]) != (sandbox_id, target.point):
        raise typed_error(409, "request_id_used", "This request id belongs to another restore.")
    if asked["finished_at"] is not None:
        return _repeated(asked)
    if begun.outdated:
        raise _outdated()
    try:
        answer = await workspace.ask(
            RESTORE_FILES,
            RestoreRequest.model_construct(request_id=body.request_id, asked_at=asked_at(asked)),
            point=target.point,
        )
    except SandboxManagerError as exc:
        # A server that refuses did nothing. Any other failure may have come after its work.
        if exc.answered and exc.status_code < 500:
            await restores.drop(restore_id=body.request_id)
        raise _restore_error(job, exc) from exc
    code = answer.get("error")
    if code == _UNKNOWN_OUTCOME and answer.get("before") is None:
        raise typed_error(503, "restore_unanswered", "It is not known whether the files changed.")
    if code == _OUTDATED:
        await restores.drop(restore_id=body.request_id)
        raise _outdated()
    # An earlier restore's failure names the state before that one.
    if code == _EARLIER or (code and answer.get("before") is None):
        await restores.drop(restore_id=body.request_id)
        raise _refusal(answer)
    thread_id = str(job["thread_id"])
    # Those before it may have ended without an answer.
    for earlier in answer.get("ended_restores") or ():
        await record_ended_restore(job_store, earlier["id"], earlier, thread_id=thread_id)
    finished = await record_ended_restore(job_store, body.request_id, answer, thread_id=thread_id)
    if heard := answer.get("heard"):
        await restores.close_unanswered(thread_id=thread_id, **heard)
    logger.info(
        "files_restored",
        extra={"event": "files_restored", "job_id": job_id, "restore_id": body.request_id},
    )
    if finished is None:
        raise typed_error(409, "files_not_restored", _FAILED)
    return _view(finished)


@router.get("/tasks/{task_id}/files/restores", response_model=FileRestoreList)
async def list_file_restores(
    job_id: TurnOfTask,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> FileRestoreList:
    """The restores of the files in this chat's workspace.

    They name no file, only how many, while a repository of the chat is closed to the owner.
    """
    job_store: Storage = require_store(store)
    job = await _owned_job(job_store, job_id, user)
    sandbox_id = _sandbox_id(job)
    if sandbox_id is None:
        return FileRestoreList(restores=[])
    rows = await job_store.file_restores.newest(sandbox_id=sandbox_id, limit=MOST_LISTED)
    restores = [_view(row) for row in rows]
    named = [part for one in restores for part in _parts(one.changes) if part.paths]
    # GitHub is asked only where there is a file name to withhold: a page reads this on a clock.
    if named and not await every_repository_open(
        job=job, user=user, store=job_store, app_credentials=app_credentials
    ):
        for part in named:
            part.paths = []
    return FileRestoreList(restores=restores)
