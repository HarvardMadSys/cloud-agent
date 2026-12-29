"""A member's workspace: its files, download, Git view, environment and SSH state."""

from __future__ import annotations

import asyncio
import functools
import json
import tempfile
from typing import TYPE_CHECKING, Annotated, Any, get_args

from fastapi import Path, Query
from fastapi.responses import StreamingResponse

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment_preparation import EnvironmentScriptFailed
from cloud_agent_host.manager_api.context import (
    ProfilingContext,
    StartSeq,
    supervised,
    supervisor_error,
    workspace_error_detail,
)
from cloud_agent_host.manager_api.models import (  # noqa: TC001 — FastAPI resolves the request models.
    EnvironmentPrepareRequest,
    FileWriteRequest,
    RestoreRequest,
    SshAccessRequest,
)
from cloud_agent_host.manager_api.routing import route
from cloud_agent_host.member_setup.history_program import RESTORE_POINT, history_answer
from cloud_agent_host.operation_call import open_call
from cloud_agent_host.refused_call import Refused
from cloud_agent_host.retained_workspace import (
    IMAGE_MAX_BYTES,
    RetainedWorkspaceError,
    list_retained_images,
    read_retained_bytes,
    read_retained_file,
    read_retained_image,
    write_retained_file,
)
from cloud_agent_host.ssh_access import apply_ssh_access
from cloud_agent_host.workspace_download import write_workspace_download
from cloud_agent_host.workspace_git import (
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
from cloud_agent_shared.contract.manager_workspaces import (
    COMMAND_REFUSALS,
    FILE_REFUSALS,
    MALFORMED,
    RESTORE_REFUSALS,
    TOO_LARGE,
    WORKSPACE_REFUSALS,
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
    from cloud_agent_host.operation_call import SandboxManagerCall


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


#: The chat's repositories, with those closed to the workspace's owner now, as a JSON list.
_ClosedFolders = Annotated[str | None, Query(max_length=8192)]


class WorkspaceRoutes:
    """What an owner reads and changes in one member's workspace."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    @route("GET", "/workspaces/{workspace_id}/files", refusals=FILE_REFUSALS)
    async def files(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        profiling: ProfilingContext,
        path: str = Query("", max_length=4096),
        closed: _ClosedFolders = None,
        editing: bool = Query(False),
    ) -> dict[str, Any]:
        """List a directory or open a file; ``editing`` opens any that a save would accept."""
        context = self._context
        settings = context.settings
        relative = _relative_path(path)
        closed_folders = _parse_closed(closed)
        preview_bytes = settings.workspace.file_preview_bytes
        if editing:
            preview_bytes = max(preview_bytes, settings.workspace.file_write_bytes)
        # Only the read can tell a file preview from a directory expansion.
        candidates = ("files.list", "files.open") if path else ("files.list",)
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

        return await context.owner_request(
            workspace_id,
            context.retained_operation,
            workspace_id,
            _read,
            call=call,
            start_seq=start_seq,
            reads_only=True,
        )

    @route("GET", "/workspaces/{workspace_id}/files/image", refusals=FILE_REFUSALS)
    async def file_image(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        path: str = Query(..., min_length=1, max_length=4096),
        closed: _ClosedFolders = None,
    ) -> dict[str, Any]:
        """Open one image file under the image bound, which is larger than a preview's."""
        relative = _relative_path(path)
        closed_folders = _parse_closed(closed)
        return await self._context.owner_request(
            workspace_id,
            self._context.retained_operation,
            workspace_id,
            lambda retained, _call: read_retained_image(retained, relative, closed=closed_folders),
            start_seq=start_seq,
            reads_only=True,
        )

    @route("GET", "/workspaces/{workspace_id}/files/bytes", refusals=FILE_REFUSALS)
    async def file_bytes(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        path: str = Query(..., min_length=1, max_length=4096),
        closed: _ClosedFolders = None,
    ) -> dict[str, Any]:
        """Open one file of any kind as base64, under the image bound."""
        relative = _relative_path(path)
        closed_folders = _parse_closed(closed)
        return await self._context.owner_request(
            workspace_id,
            self._context.retained_operation,
            workspace_id,
            lambda retained, _call: read_retained_bytes(retained, relative, closed=closed_folders),
            start_seq=start_seq,
            reads_only=True,
        )

    @route("GET", "/workspaces/{workspace_id}/artifacts/images", refusals=FILE_REFUSALS)
    async def artifact_images(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        since: float = Query(0.0, ge=0.0),
        closed: _ClosedFolders = None,
    ) -> dict[str, Any]:
        """The images saved under the artifacts directory since a Unix time, newest first."""
        closed_folders = _parse_closed(closed)
        return await self._context.owner_request(
            workspace_id,
            self._context.retained_operation,
            workspace_id,
            lambda retained, _call: list_retained_images(
                retained, since=since, closed=closed_folders
            ),
            start_seq=start_seq,
            reads_only=True,
        )

    @route("PUT", "/workspaces/{workspace_id}/files", refusals=FILE_REFUSALS)
    async def write_file(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        body: FileWriteRequest,
        path: str = Query(..., min_length=1, max_length=4096),
        closed: _ClosedFolders = None,
    ) -> dict[str, Any]:
        """Replace one file's content."""
        settings = self._context.settings
        relative = _relative_path(path)
        closed_folders = _parse_closed(closed)
        return await self._context.owner_save(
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

    @route("GET", "/workspaces/{workspace_id}/history/{point}", refusals=RESTORE_REFUSALS)
    async def compare_history(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        point: str = Path(..., pattern=RESTORE_POINT),
    ) -> dict[str, Any]:
        """What putting the files back to a restore point would change now.

        ``error`` names why it cannot be told, such as ``unknown_point``.
        """
        context = self._context

        def compare(_retained: RetainedChatBackend, _call: SandboxManagerCall) -> dict[str, Any]:
            owner = context.require_shared_supervisor()
            return history_answer(lambda: owner.history.compare_with_point(workspace_id, point))

        return await context.owner_command(workspace_id, compare, start_seq=start_seq)

    @route("POST", "/workspaces/{workspace_id}/history/{point}/restore", refusals=RESTORE_REFUSALS)
    async def restore_history(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        body: RestoreRequest,
        point: str = Path(..., pattern=RESTORE_POINT),
    ) -> dict[str, Any]:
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

        return await context.endpoint_calls.run_on(context.preparation_pool, restore)

    @route("GET", "/workspaces/{workspace_id}/archive", refusals=COMMAND_REFUSALS)
    async def workspace_archive(self, workspace_id: str, start_seq: StartSeq) -> StreamingResponse:
        """Send workspace files without Git metadata, or refuse the download whole.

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
                    "The workspace, including its Git data, is larger than this server's "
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

    @route("GET", "/workspaces/{workspace_id}/environment/status", refusals=WORKSPACE_REFUSALS)
    async def environment_status(self, workspace_id: str, binding_id: str) -> dict[str, Any]:
        """Report how far the workspace's environment preparation has come."""
        context = self._context

        def read_status() -> dict[str, Any]:
            return context.environment_preparation.status(
                context.retained_owner(workspace_id).backend(workspace_id), binding_id
            )

        # The page asks every few seconds, whether or not the last question was answered.
        return await context.joined_reads.read(
            f"environment {workspace_id} {binding_id}", context.container_pool, read_status
        )

    @route("POST", "/workspaces/{workspace_id}/environment/cancel", refusals=WORKSPACE_REFUSALS)
    async def environment_cancel(self, workspace_id: str, activation_owner: str) -> dict[str, bool]:
        """Cancel the named activation's environment preparation."""
        context = self._context

        def cancel() -> None:
            context.retained_owner(workspace_id).cancel_environment(workspace_id, activation_owner)

        await context.endpoint_calls.run(cancel)
        return {"cancelled": True}

    @route("POST", "/workspaces/{workspace_id}/environment/prepare", refusals=WORKSPACE_REFUSALS)
    async def prepare_environment(
        self, workspace_id: str, start_seq: StartSeq, body: EnvironmentPrepareRequest
    ) -> dict[str, Any]:
        """Prepare the workspace for its exact environment binding."""
        context = self._context
        # The supervisor's lock stays off the event loop.
        owner = await context.endpoint_calls.run(context.retained_owner, workspace_id)
        # Only a script's own failure is told; any other keeps its message in this process.
        with supervised(EnvironmentScriptFailed):
            return await context.endpoint_calls.run_on(
                context.preparation_pool,
                owner.prepare_environment,
                workspace_id,
                body.environment,
                context.environment_preparation,
                activation_owner=body.activation_owner,
                start_seq=start_seq,
            )

    @route("PUT", "/workspaces/{workspace_id}/ssh-access", refusals=WORKSPACE_REFUSALS)
    async def sync_ssh_access(self, workspace_id: str, body: SshAccessRequest) -> dict[str, Any]:
        """Converge a running group to its owner's SSH state; a stopped one waits for its turn."""
        context = self._context

        def sync() -> dict[str, Any]:
            retained = context.retained_owner(workspace_id).backend(workspace_id)
            current = retained.manager.inspect(retained.spec.container_name)
            if current is None or not current.running:
                return {"newest": False, "running": False}
            retained.manager.require_network(retained.spec)
            return {
                **apply_ssh_access(
                    retained.manager,
                    retained.spec,
                    body.access,
                    starting_thread_id=workspace_id if body.starting else None,
                ),
                "running": True,
            }

        try:
            return await context.ordered_step(f"ssh {workspace_id}", sync)
        except RetainedWorkspaceError as exc:
            raise Refused(exc.refusal, exc.message) from exc
        except (SandboxError, ValueError) as exc:
            raise supervisor_error(exc) from exc

    @route("GET", "/workspaces/{workspace_id}/git", refusals=COMMAND_REFUSALS)
    async def git(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        base_sha: str | None = Query(None, max_length=64),
        metadata: bool = False,
        changes_limit: int | None = Query(None, ge=0, le=10_000),
        mounts: str | None = Query(None, max_length=8192),
    ) -> dict[str, Any]:
        """Inspect the workspace's Git state against ``base_sha`` (or multi-repo ``mounts``).

        ``changes_limit`` applies to ``metadata`` alone.
        """
        settings = self._context.settings
        parsed_mounts = _parse_mounts(mounts)
        if parsed_mounts:
            multi_op = (
                functools.partial(run_multi_git_metadata, changes_limit=changes_limit)
                if metadata
                else run_multi_git
            )
            return await self._context.owner_command(
                workspace_id,
                lambda retained, _call: multi_op(
                    retained,
                    "/workspace",
                    parsed_mounts,
                    timeout_s=settings.workspace.command_timeout_s,
                    max_output_bytes=settings.workspace.command_output_bytes,
                ),
                start_seq=start_seq,
            )
        operation = (
            functools.partial(run_git_metadata, changes_limit=changes_limit)
            if metadata
            else run_git
        )
        return await self._context.owner_command(
            workspace_id,
            lambda retained, _call: operation(
                retained,
                "/workspace",
                base_sha,
                timeout_s=settings.workspace.command_timeout_s,
                max_output_bytes=settings.workspace.command_output_bytes,
            ),
            start_seq=start_seq,
        )

    @route("GET", "/workspaces/{workspace_id}/git/file", refusals=COMMAND_REFUSALS)
    async def git_file(
        self,
        workspace_id: str,
        start_seq: StartSeq,
        path: str = Query(..., min_length=1, max_length=4096),
        base_sha: str | None = Query(None, max_length=64),
        mounts: str | None = Query(None, max_length=8192),
    ) -> dict[str, Any]:
        """Open one file as ``base_sha`` has it, as base64, under the image bound."""
        relative = _relative_path(path)
        parsed_mounts = _parse_mounts(mounts)
        settings = self._context.settings
        if parsed_mounts:
            return await self._context.owner_command(
                workspace_id,
                lambda retained, _call: read_multi_base_file(
                    retained,
                    "/workspace",
                    parsed_mounts,
                    relative,
                    max_bytes=IMAGE_MAX_BYTES,
                    timeout_s=settings.workspace.command_timeout_s,
                ),
                start_seq=start_seq,
            )
        return await self._context.owner_command(
            workspace_id,
            lambda retained, _call: read_base_file(
                retained,
                "/workspace",
                base_sha,
                relative,
                max_bytes=IMAGE_MAX_BYTES,
                timeout_s=settings.workspace.command_timeout_s,
            ),
            start_seq=start_seq,
        )
