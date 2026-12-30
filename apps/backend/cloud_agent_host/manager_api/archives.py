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
    SharedInitialArchiveRequest,
    SharedInitialArchiveStatusRequest,
)
from cloud_agent_host.manager_api.routing import route, serves
from cloud_agent_host.refused_call import Refused
from cloud_agent_host.supervisor.sandbox_deletion_backup import ArchiveIdentity
from cloud_agent_host.workspace.workspace_git import COMMIT_SHA
from cloud_agent_shared.contract.manager_deletion import (
    ABORT_DELETION,
    DELETE_ARCHIVED,
    DISCARD_ABSENT,
    DISCARD_SANDBOX,
    PREPARE_ARCHIVE,
    SEND_ARCHIVE,
    AbortedDeletion,
    AbsentSandbox,
    ArchivedDeletion,
    DiscardedSandbox,
    PreparedArchive,
    SandboxAbsentDiscardRequest,
    SandboxArchiveCommitRequest,
    SandboxArchiveDiscardRequest,
    SandboxArchivePrepareRequest,
    SandboxArchiveUploadRequest,
    SentParts,
    StoredPart,
)
from cloud_agent_shared.contract.manager_workspaces import NO_ROOM, TOO_LARGE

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
                # A marker counts even while archives are off, so only a container that can hold
                # none is spared the read of it, and the freeze around that.
                unneeded=controller.initial_off if body.new_container else None,
            ),
            SandboxError,
            ValueError,
            safe_detail=archive_failure_http_detail,
            executor=self._context.archive_pool,
        )

    @serves(PREPARE_ARCHIVE)
    async def prepare_sandbox_archive(
        self, thread_id: str, body: SandboxArchivePrepareRequest
    ) -> PreparedArchive:
        """Prepare one admin deletion's archive of the exact stopped group."""
        identity = _sandbox_archive_identity(thread_id, body)

        def prepare() -> dict[str, Any]:
            try:
                return self._context.deletion_backup.prepare(identity)
            except ArchiveExportTooLarge as exc:
                raise Refused(TOO_LARGE, str(exc)) from exc
            except ArchiveNoSpace as exc:
                raise Refused(NO_ROOM, str(exc)) from exc
            except (SandboxError, OSError) as exc:
                # Other programs can fill the disk between two checks of the free space.
                if not disk_was_full(exc):
                    raise
                raise Refused(NO_ROOM, "the disk was full before the archive was packed") from exc

        return PreparedArchive.model_construct(**await self._deletion_step(prepare))

    @serves(SEND_ARCHIVE)
    async def upload_sandbox_archive(
        self, thread_id: str, body: SandboxArchiveUploadRequest
    ) -> SentParts:
        """Send some of the prepared archive's parts with requests the control plane signed."""
        sent = await self._deletion_step(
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
        parts = [StoredPart.model_construct(**part) for part in sent.pop("parts")]
        return SentParts.model_construct(**sent, parts=parts)

    @serves(DELETE_ARCHIVED)
    async def commit_sandbox_archive_deletion(
        self, thread_id: str, body: SandboxArchiveCommitRequest
    ) -> ArchivedDeletion:
        """Commit an admin deletion whose stored archive the control plane verified."""
        deleted = await self._deletion_step(
            self._context.deletion_backup.commit,
            _sandbox_archive_identity(thread_id, body),
            sha256=body.sha256,
            size_bytes=body.size_bytes,
        )
        return ArchivedDeletion.model_construct(**deleted)

    @serves(DISCARD_SANDBOX)
    async def discard_sandbox_without_archive(
        self, thread_id: str, body: SandboxArchiveDiscardRequest
    ) -> DiscardedSandbox:
        """Run an admin deletion that uploads no archive."""
        discarded = await self._deletion_step(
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
        return DiscardedSandbox.model_construct(**discarded)

    @serves(DISCARD_ABSENT)
    async def discard_absent_sandbox(
        self, thread_id: str, body: SandboxAbsentDiscardRequest
    ) -> AbsentSandbox:
        """Run an admin deletion of a sandbox that never recorded a container."""
        absent = await self._deletion_step(
            self._context.deletion_backup.discard_absent,
            body.request_id,
            thread_id=thread_id,
            sandbox_id=body.sandbox_id,
            generation=body.generation,
        )
        return AbsentSandbox.model_construct(**absent)

    @serves(ABORT_DELETION)
    async def abort_sandbox_archive(
        self, thread_id: str, body: SandboxArchivePrepareRequest
    ) -> AbortedDeletion:
        """Abort one prepared admin deletion."""
        aborted = await self._deletion_step(
            self._context.deletion_backup.abort,
            _sandbox_archive_identity(thread_id, body),
        )
        return AbortedDeletion.model_construct(**aborted)
