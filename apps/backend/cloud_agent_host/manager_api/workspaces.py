"""A member's workspace: its files, download, Git view, environment and SSH state."""

from __future__ import annotations

import asyncio
import json
import tempfile
from typing import TYPE_CHECKING, Annotated, Any, get_args

from fastapi import Path, Query
from fastapi.responses import StreamingResponse

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment.environment_preparation import EnvironmentScriptFailed
from cloud_agent_host.manager_api.context import (
    ProfilingContext,
    StartSeq,
    supervised,
    supervisor_error,
    workspace_error_detail,
)
from cloud_agent_host.manager_api.operation_call import open_call
from cloud_agent_host.manager_api.routing import serves, streams
from cloud_agent_host.member_setup.history_program import history_answer
from cloud_agent_host.refused_call import Refused
from cloud_agent_host.ssh_access import apply_ssh_access
from cloud_agent_host.workspace.retained_workspace import (
    IMAGE_MAX_BYTES,
    RetainedWorkspaceError,
    list_retained_images,
    read_retained_bytes,
    read_retained_file,
    read_retained_image,
    write_retained_file,
)
from cloud_agent_host.workspace.workspace_download import write_workspace_download
from cloud_agent_host.workspace.workspace_git import (
    COMMIT_SHA,
    GitMount,
    read_base_file,
    read_multi_base_file,
    run_git,
    run_git_metadata,
    run_multi_git,
    run_multi_git_metadata,
    validate_git_mount,
)
from cloud_agent_shared.contract.manager_environment import (
    APPLY_SSH_ACCESS,
    CANCEL_PREPARATION,
    PREPARE_ENVIRONMENT,
    READ_PREPARATION,
    EnvironmentCancelRequest,
    EnvironmentPrepareRequest,
    EnvironmentStatus,
    EnvironmentStatusRequest,
    PreparationCancelled,
    PreparedEnvironment,
    SshAccessApplied,
    SshAccessRequest,
)
from cloud_agent_shared.contract.manager_files import (
    COMPARE_FILES,
    DOWNLOAD_WORKSPACE,
    LIST_IMAGES,
    OPEN_IMAGE,
    OPEN_PATH,
    READ_BASE_FILE,
    READ_BYTES,
    READ_GIT,
    RESTORE_FILES,
    RESTORE_POINT,
    SAVE_FILE,
    ArtifactImages,
    ArtifactImagesRequest,
    BaseFile,
    FileView,
    FileWriteRequest,
    GitFileRequest,
    GitRequest,
    GitView,
    RestoreComparison,
    RestoreOutcome,
    RestoreRequest,
    WorkspaceFileRequest,
    WorkspacePathRequest,
)
from cloud_agent_shared.contract.manager_workspaces import (
    MALFORMED,
    TOO_LARGE,
)
from cloud_agent_shared.workspace_browser import (
    ClosedReason,
    WorkspacePathError,
    normalize_workspace_path,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent_host.container.retained_backend import RetainedChatBackend
    from cloud_agent_host.manager_api.context import ManagerContext
    from cloud_agent_host.manager_api.operation_call import SandboxManagerCall


def _relative_path(raw: str | None) -> str:
    try:
        return normalize_workspace_path(raw)
    except WorkspacePathError as exc:
        raise Refused(MALFORMED, str(exc)) from exc


def _parse_mounts(raw: str | None) -> list[GitMount]:
    if not raw:
        return []
    try:
        decoded = json.loads(raw)
    except ValueError as exc:
        raise Refused(MALFORMED, "invalid mounts payload") from exc
    if not isinstance(decoded, list) or not 1 <= len(decoded) <= 10:
        raise Refused(MALFORMED, "mounts must name 1..10 repositories")
    mounts: list[GitMount] = []
    for item in decoded:
        if not isinstance(item, dict):
            raise Refused(MALFORMED, "invalid mount entry")
        repo = str(item.get("repo") or "").strip()
        mount_path = validate_git_mount(str(item.get("mount_path") or ""))
        base_sha = item.get("base_sha")
        if base_sha is not None:
            base_sha = str(base_sha)
            if not COMMIT_SHA.fullmatch(base_sha):
                raise Refused(MALFORMED, "base SHA is not a commit hash")
        if not repo:
            raise Refused(MALFORMED, "mount repo is required")
        closed = item.get("closed")
        if closed is not None and closed not in get_args(ClosedReason):
            raise Refused(MALFORMED, "invalid mount entry")
        mounts.append(GitMount(repo=repo, mount_path=mount_path, base_sha=base_sha, closed=closed))
    return mounts


def _parse_closed(raw: str | None) -> list[str]:
    """The chat's repositories (:func:`repository_folders`), when a file request may not reach all."""
    if not raw:
        return []
    try:
        decoded = json.loads(raw)
    except ValueError as exc:
        raise Refused(MALFORMED, "invalid closed payload") from exc
    if not isinstance(decoded, list) or not 1 <= len(decoded) <= 10:
        raise Refused(MALFORMED, "closed must name 1..10 folders")
    for entry in decoded:
        folder, _, repo = str(entry).removeprefix("+").partition("=")
        validate_git_mount(folder)
        if "=" in repo or "\0" in repo:
            raise Refused(MALFORMED, "invalid closed payload")
    return [str(entry) for entry in decoded]


class WorkspaceRoutes:
    """What an owner reads and changes in one member's workspace."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    @serves(OPEN_PATH)
    async def files(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        profiling: ProfilingContext,
        query: Annotated[WorkspacePathRequest, Query()],
    ) -> FileView:
        """List a directory or open a file."""
        context = self._context
        settings = context.settings
        relative = _relative_path(query.path)
        closed_folders = _parse_closed(query.closed)
        preview_bytes = settings.workspace.file_preview_bytes
        if query.editing:
            preview_bytes = max(preview_bytes, settings.workspace.file_write_bytes)
        # Only the read can tell a file preview from a directory expansion.
        candidates = ("files.list", "files.open") if query.path else ("files.list",)
        call = open_call(profiling, operations=candidates)

        def _read(retained: Any, active: SandboxManagerCall) -> dict[str, Any]:
            body = read_retained_file(
                retained,
                relative,
                max_preview_bytes=preview_bytes,
                max_directory_entries=settings.workspace.directory_entries,
                observer=active.recorder,
                closed=closed_folders,
            )
            kind = str(body.get("kind") or "")
            if kind == "directory":
                active.set_operation("files.list")
            elif kind in {"file", "symlink"}:
                active.set_operation("files.open")
            return body

        read = await context.owner_request(
            workspace_id,
            context.retained_operation,
            workspace_id,
            _read,
            call=call,
            start_seq=start_seq,
            reads_only=True,
        )
        return FileView.model_construct(**read)

    @serves(OPEN_IMAGE)
    async def file_image(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        query: Annotated[WorkspaceFileRequest, Query()],
    ) -> FileView:
        """Open one image file under the image bound, which is larger than a preview's."""
        relative = _relative_path(query.path)
        closed_folders = _parse_closed(query.closed)
        read = await self._context.owner_request(
            workspace_id,
            self._context.retained_operation,
            workspace_id,
            lambda retained, _call: read_retained_image(retained, relative, closed=closed_folders),
            start_seq=start_seq,
            reads_only=True,
        )
        return FileView.model_construct(**read)

    @serves(READ_BYTES)
    async def file_bytes(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        query: Annotated[WorkspaceFileRequest, Query()],
    ) -> FileView:
        """Open one file of any kind as base64, under the image bound."""
        relative = _relative_path(query.path)
        closed_folders = _parse_closed(query.closed)
        read = await self._context.owner_request(
            workspace_id,
            self._context.retained_operation,
            workspace_id,
            lambda retained, _call: read_retained_bytes(retained, relative, closed=closed_folders),
            start_seq=start_seq,
            reads_only=True,
        )
        return FileView.model_construct(**read)

    @serves(LIST_IMAGES)
    async def artifact_images(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        query: Annotated[ArtifactImagesRequest, Query()],
    ) -> ArtifactImages:
        """The images saved under the artifacts directory since a Unix time, newest first."""
        closed_folders = _parse_closed(query.closed)
        found = await self._context.owner_request(
            workspace_id,
            self._context.retained_operation,
            workspace_id,
            lambda retained, _call: list_retained_images(
                retained, since=query.since, closed=closed_folders
            ),
            start_seq=start_seq,
            reads_only=True,
        )
        return ArtifactImages.model_construct(**found)

    @serves(SAVE_FILE)
    async def write_file(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        body: FileWriteRequest,
        query: Annotated[WorkspaceFileRequest, Query()],
    ) -> FileView:
        """Replace one file's content."""
        settings = self._context.settings
        relative = _relative_path(query.path)
        closed_folders = _parse_closed(query.closed)
        saved = await self._context.owner_save(
            workspace_id,
            lambda retained, until: write_retained_file(
                retained,
                relative,
                body.content,
                max_write_bytes=settings.workspace.file_write_bytes,
                max_preview_bytes=settings.workspace.file_preview_bytes,
                max_directory_entries=settings.workspace.directory_entries,
                closed=closed_folders,
                until=until,
            ),
            start_seq=start_seq,
        )
        return FileView.model_construct(**saved)

    @serves(COMPARE_FILES)
    async def compare_history(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        point: str = Path(..., pattern=RESTORE_POINT),
    ) -> RestoreComparison:
        """What putting the files back to a restore point would change now.

        ``error`` names why it cannot be told, such as ``unknown_point``.
        """
        context = self._context

        def compare(_retained: RetainedChatBackend, _call: SandboxManagerCall) -> dict[str, Any]:
            owner = context.require_shared_supervisor()
            return history_answer(lambda: owner.history.compare_with_point(workspace_id, point))

        found = await context.owner_command(workspace_id, compare, start_seq=start_seq)
        return RestoreComparison.model_construct(**found)

    @serves(RESTORE_FILES)
    async def restore_history(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        body: RestoreRequest,
        point: str = Path(..., pattern=RESTORE_POINT),
    ) -> RestoreOutcome:
        """Put the files back to a restore point, once no run uses them.

        The answer names the point that reverses it. A repeated request changes nothing more.
        """
        context = self._context

        def restore() -> dict[str, Any]:
            owner = context.retained_owner(workspace_id)
            with supervised(SandboxError, ValueError, safe_detail=workspace_error_detail):
                return history_answer(
                    lambda: owner.history.restore_point(
                        workspace_id,
                        point,
                        request_id=body.request_id,
                        asked_at=body.asked_at,
                        start_seq=start_seq,
                    )
                )

        done = await context.endpoint_calls.run_on(context.preparation_pool, restore)
        return RestoreOutcome.model_construct(**done)

    @streams(DOWNLOAD_WORKSPACE)
    async def workspace_archive(self, workspace_id: str, start_seq: StartSeq) -> StreamingResponse:
        """Send the user's own workspace files, or refuse the download whole.

        The archive is spooled before the first byte is sent, so a workspace over the limit is
        refused with 413 rather than arriving as a truncated file.
        """
        limits = self._context.settings.workspace
        spool = tempfile.TemporaryFile(  # noqa: SIM115 — handed to the response body.
            prefix="cloud-agent-workspace-download-"
        )

        def export(retained: RetainedChatBackend, _call: SandboxManagerCall) -> dict[str, Any]:
            try:
                with tempfile.TemporaryFile(prefix="cloud-agent-workspace-export-") as source:
                    retained.manager.files.export_archive(
                        retained.spec, CHAT_WORKDIR, source, max_bytes=limits.download_bytes
                    )
                    source.seek(0)
                    write_workspace_download(source, spool)
            except ArchiveExportTooLarge as exc:
                raise Refused(
                    TOO_LARGE,
                    "The workspace, including its Git data and the packages in "
                    ".cloud-agent-tools, is larger than this server's "
                    f"{limits.download_mib} MiB download limit.",
                ) from exc
            return {}

        try:
            await self._context.owner_command(workspace_id, export, start_seq=start_seq)
        except BaseException:
            spool.close()
            raise
        size = spool.tell()
        spool.seek(0)

        async def body() -> AsyncIterator[bytes]:
            try:
                while chunk := await asyncio.to_thread(spool.read, 1024 * 1024):
                    yield chunk
            finally:
                spool.close()

        return StreamingResponse(
            body(),
            media_type="application/gzip",
            headers={"Content-Length": str(size), "Cache-Control": "no-store"},
        )

    @serves(READ_PREPARATION)
    async def environment_status(
        self, workspace_id: str, query: Annotated[EnvironmentStatusRequest, Query()]
    ) -> EnvironmentStatus:
        """Report how far the workspace's environment preparation has come."""
        context = self._context

        def read_status() -> dict[str, Any]:
            return context.environment_preparation.status(
                context.retained_owner(workspace_id).backend(workspace_id), query.binding_id
            )

        # The page asks every few seconds, whether or not the last question was answered.
        receipt = await context.joined_reads.read(
            f"environment {workspace_id} {query.binding_id}", context.container_pool, read_status
        )
        return EnvironmentStatus.model_construct(**receipt)

    @serves(CANCEL_PREPARATION)
    async def environment_cancel(
        self, workspace_id: str, query: Annotated[EnvironmentCancelRequest, Query()]
    ) -> PreparationCancelled:
        """Cancel the named activation's environment preparation."""
        context = self._context

        def cancel() -> None:
            context.retained_owner(workspace_id).cancel_environment(
                workspace_id, query.activation_owner
            )

        await context.endpoint_calls.run(cancel)
        return PreparationCancelled.model_construct(cancelled=True)

    @serves(PREPARE_ENVIRONMENT)
    async def prepare_environment(
        self, workspace_id: str, start_seq: StartSeq, body: EnvironmentPrepareRequest
    ) -> PreparedEnvironment:
        """Prepare the workspace for its exact environment binding."""
        context = self._context
        # The supervisor's lock stays off the event loop.
        owner = await context.endpoint_calls.run(context.retained_owner, workspace_id)
        # Only a script's own failure is told; any other keeps its message in this process.
        with supervised(EnvironmentScriptFailed):
            receipt = await context.endpoint_calls.run_on(
                context.preparation_pool,
                owner.prepare_environment,
                workspace_id,
                body.environment,
                context.environment_preparation,
                activation_owner=body.activation_owner,
                start_seq=start_seq,
            )
        return PreparedEnvironment.model_construct(**receipt)

    @serves(APPLY_SSH_ACCESS)
    async def sync_ssh_access(self, workspace_id: str, body: SshAccessRequest) -> SshAccessApplied:
        """Converge a running group to its owner's SSH state; a stopped one waits for its turn."""
        context = self._context

        def sync() -> SshAccessApplied:
            retained = context.retained_owner(workspace_id).backend(workspace_id)
            current = retained.manager.inspect(retained.spec.container_name)
            if current is None or not current.running:
                return SshAccessApplied.model_construct(newest=False, running=False)
            retained.manager.require_network(retained.spec)
            applied = apply_ssh_access(
                retained.manager,
                retained.spec,
                body.access,
                starting_thread_id=workspace_id if body.starting else None,
            )
            return SshAccessApplied.model_construct(**applied, running=True)

        try:
            return await context.ordered_step(f"ssh {workspace_id}", sync)
        except RetainedWorkspaceError as exc:
            raise Refused(exc.refusal, exc.message) from exc
        except (SandboxError, ValueError) as exc:
            raise supervisor_error(exc) from exc

    @serves(READ_GIT)
    async def git(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        query: Annotated[GitRequest, Query()],
    ) -> GitView:
        """Inspect the workspace's Git state against ``base_sha`` (or multi-repo ``mounts``)."""
        settings = self._context.settings
        parsed_mounts = _parse_mounts(query.mounts)

        def inspect(retained: RetainedChatBackend, _call: SandboxManagerCall) -> dict[str, Any]:
            limits: dict[str, Any] = {
                "timeout_s": settings.workspace.command_timeout_s,
                "max_output_bytes": settings.workspace.command_output_bytes,
            }
            if query.metadata:
                limits["changes_limit"] = query.changes_limit
            if parsed_mounts:
                multi_op = run_multi_git_metadata if query.metadata else run_multi_git
                return multi_op(retained, "/workspace", parsed_mounts, **limits)
            operation = run_git_metadata if query.metadata else run_git
            return operation(retained, "/workspace", query.base_sha, **limits)

        view = await self._context.owner_command(workspace_id, inspect, start_seq=start_seq)
        return GitView.model_construct(**view)

    @serves(READ_BASE_FILE)
    async def git_file(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        query: Annotated[GitFileRequest, Query()],
    ) -> BaseFile:
        """Open one file as ``base_sha`` has it, as base64, under the image bound."""
        relative = _relative_path(query.path)
        parsed_mounts = _parse_mounts(query.mounts)
        settings = self._context.settings

        def read(retained: RetainedChatBackend, _call: SandboxManagerCall) -> dict[str, Any]:
            limits: dict[str, Any] = {
                "max_bytes": IMAGE_MAX_BYTES,
                "timeout_s": settings.workspace.command_timeout_s,
            }
            if parsed_mounts:
                return read_multi_base_file(
                    retained, "/workspace", parsed_mounts, relative, **limits
                )
            return read_base_file(retained, "/workspace", query.base_sha, relative, **limits)

        file = await self._context.owner_command(workspace_id, read, start_seq=start_seq)
        return BaseFile.model_construct(**file)
