"""A group's archives: the pre-prompt baseline, and the admin deletion's final copy."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from cloud_agent_host.archive.archive_failure_diagnostics import archive_failure_http_detail
from cloud_agent_host.archive.sandbox_archive_presigned import SignedArchiveRequest
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace, disk_was_full
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.manager_api.context import shared_spec
from cloud_agent_host.manager_api.models import (  # noqa: TC001 — FastAPI resolves the request models.
    SandboxAbsentDiscardRequest,
    SandboxArchiveCommitRequest,
    SandboxArchiveDiscardRequest,
    SandboxArchivePrepareRequest,
    SandboxArchiveUploadRequest,
    SharedInitialArchiveRequest,
    SharedInitialArchiveStatusRequest,
)
from cloud_agent_host.manager_api.routing import route
from cloud_agent_host.supervisor.sandbox_deletion_backup import ArchiveIdentity
from cloud_agent_host.workspace_git import COMMIT_SHA

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.manager_api.context import ManagerContext


def _sandbox_archive_identity(
    thread_id: str, body: SandboxArchivePrepareRequest
) -> ArchiveIdentity:
    return ArchiveIdentity(
        thread_id=thread_id,
        request_id=body.request_id,
        generation=body.generation,
        expected_container_id=body.expected_container_id,
        archive_key=body.archive_key,
    )


class ArchiveRoutes:
    """The initial archive a fresh activation stores, and the admin deletion's archive."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    async def _deletion_step(
        self, step: Callable[..., dict[str, Any]], /, *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        """Run one step of an admin deletion on the archive pool."""
        return await self._context.supervisor_call(
            lambda _supervisor: step(*args, **kwargs),
            SandboxError,
            ValueError,
            executor=self._context.archive_pool,
        )

    @route("POST", "/shared-sandboxes/{thread_id}/archive-initial/status")
    async def shared_initial_archive_status(
        self, thread_id: str, body: SharedInitialArchiveStatusRequest
    ) -> dict[str, Any]:
        """Resolve a crash-committed pre-prompt baseline before reset/setup."""
        self._context.require_shared_supervisor()
        if thread_id != body.origin_thread_id:
            raise HTTPException(status_code=422, detail="initial archive must name the origin")
        controller = self._context.archive_controller
        if controller is None:
            return {"enabled": False, "prepared": False, "stored": False}
        return await self._context.supervisor_call(
            lambda owner: owner.capture_initial_archive(
                thread_id,
                body.token,
                expected_spec=shared_spec(body),
                expected_container_id=body.expected_container_id,
                capture=lambda backend, _spec, _members, marker: controller.probe_initial(
                    backend,
                    expected_container_id=body.expected_container_id,
                    preparation_id=body.preparation_id,
                    marker_payload=marker,
                ),
            ),
            SandboxError,
            ValueError,
            safe_detail=archive_failure_http_detail,
            executor=self._context.archive_pool,
        )

    @route("POST", "/shared-sandboxes/{thread_id}/archive-initial")
    async def capture_shared_initial_archive(
        self, thread_id: str, body: SharedInitialArchiveRequest
    ) -> dict[str, Any]:
        """Persist the exact prepared workspace before any resident/prompt."""
        self._context.require_shared_supervisor()
        if thread_id != body.origin_thread_id:
            raise HTTPException(status_code=422, detail="initial archive must name the origin")
        if not COMMIT_SHA.fullmatch(body.base_sha):
            raise HTTPException(status_code=422, detail="base SHA is invalid")
        controller = self._context.archive_controller
        if controller is None:
            return {"enabled": False, "stored": False}
        return await self._context.supervisor_call(
            lambda owner: owner.capture_initial_archive(
                thread_id,
                body.token,
                expected_spec=shared_spec(body),
                expected_container_id=body.expected_container_id,
                capture=lambda backend, _spec, _members, marker: controller.capture_initial(
                    backend,
                    expected_container_id=body.expected_container_id,
                    preparation_id=body.preparation_id,
                    base_sha=body.base_sha,
                    marker_payload=marker,
                ),
            ),
            SandboxError,
            ValueError,
            safe_detail=archive_failure_http_detail,
            executor=self._context.archive_pool,
        )

    @route("POST", "/shared-sandboxes/{thread_id}/admin-delete/prepare")
    async def prepare_sandbox_archive(
        self, thread_id: str, body: SandboxArchivePrepareRequest
    ) -> dict[str, Any]:
        """Prepare one admin deletion's archive of the exact stopped group."""
        identity = _sandbox_archive_identity(thread_id, body)

        def prepare() -> dict[str, Any]:
            try:
                return self._context.deletion_backup.prepare(identity)
            except ArchiveExportTooLarge as exc:
                raise HTTPException(status_code=413, detail=str(exc)) from exc
            except ArchiveNoSpace as exc:
                raise HTTPException(status_code=507, detail=str(exc)) from exc
            except (SandboxError, OSError) as exc:
                # Other programs can fill the disk between two checks of the free space.
                if not disk_was_full(exc):
                    raise
                raise HTTPException(
                    status_code=507, detail="the disk was full before the archive was packed"
                ) from exc

        return await self._deletion_step(prepare)

    @route("POST", "/shared-sandboxes/{thread_id}/admin-delete/upload")
    async def upload_sandbox_archive(
        self, thread_id: str, body: SandboxArchiveUploadRequest
    ) -> dict[str, Any]:
        """Send some of the prepared archive's parts with requests the control plane signed."""
        return await self._deletion_step(
            self._context.deletion_backup.upload,
            _sandbox_archive_identity(thread_id, body),
            sha256=body.sha256,
            size_bytes=body.size_bytes,
            upload_id=body.upload_id,
            parts={
                part.number: SignedArchiveRequest(
                    method="PUT",
                    url=part.url,
                    headers=part.headers,
                    expires_in=part.expires_in,
                )
                for part in body.parts
            },
        )

    @route("POST", "/shared-sandboxes/{thread_id}/admin-delete/commit")
    async def commit_sandbox_archive_deletion(
        self, thread_id: str, body: SandboxArchiveCommitRequest
    ) -> dict[str, Any]:
        """Commit an admin deletion whose stored archive the control plane verified."""
        return await self._deletion_step(
            self._context.deletion_backup.commit,
            _sandbox_archive_identity(thread_id, body),
            sha256=body.sha256,
            size_bytes=body.size_bytes,
        )

    @route("POST", "/shared-sandboxes/{thread_id}/admin-delete/discard")
    async def discard_sandbox_without_archive(
        self, thread_id: str, body: SandboxArchiveDiscardRequest
    ) -> dict[str, Any]:
        """Run an admin deletion that uploads no archive."""
        return await self._deletion_step(
            self._context.deletion_backup.discard,
            ArchiveIdentity(
                thread_id=thread_id,
                request_id=body.request_id,
                generation=body.generation,
                expected_container_id=body.expected_container_id,
                archive_key="",
            ),
            sandbox_id=body.sandbox_id,
        )

    @route("POST", "/shared-sandboxes/{thread_id}/admin-delete/discard-absent")
    async def discard_absent_sandbox(
        self, thread_id: str, body: SandboxAbsentDiscardRequest
    ) -> dict[str, Any]:
        """Run an admin deletion of a sandbox that never recorded a container."""
        return await self._deletion_step(
            self._context.deletion_backup.discard_absent,
            body.request_id,
            thread_id=thread_id,
            sandbox_id=body.sandbox_id,
            generation=body.generation,
        )

    @route("POST", "/shared-sandboxes/{thread_id}/admin-delete/abort")
    async def abort_sandbox_archive(
        self, thread_id: str, body: SandboxArchivePrepareRequest
    ) -> dict[str, Any]:
        """Abort one prepared admin deletion."""
        return await self._deletion_step(
            self._context.deletion_backup.abort,
            _sandbox_archive_identity(thread_id, body),
        )
