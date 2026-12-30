"""What the control plane asks a host's Sandbox Manager to delete a stopped sandbox.

A deletion with an archive has three steps. The host packs the container, sends the parts with
requests that the control plane signed, and removes the container once the stored archive was
checked. Each answer repeats what the request was about, and the control plane compares it: an
answer about another request or container ends nothing.
"""

from __future__ import annotations

from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent_shared.contract.call import (
    INVALID,
    UNAVAILABLE,
    Call,
    NoFields,
    ProvedCount,
    ProvedFlag,
    ProvedText,
    readable_or,
)
from cloud_agent_shared.contract.manager_members import CONFLICTS, GONE, MemberState
from cloud_agent_shared.contract.manager_workspaces import NO_ROOM, TOO_LARGE
from cloud_agent_shared.sandbox_archive_settings import (
    MAX_DELETION_ARCHIVE_BYTES,
    MAX_MULTIPART_PARTS,
    MAX_SIGNED_EXPIRES_S,
    MAX_SIGNED_OPERATIONS,
)


class SandboxArchivePrepareRequest(BaseModel):
    """Exact stopped identity and immutable S3 object for one admin deletion."""

    request_id: str = Field(..., min_length=1, max_length=128)
    generation: int = Field(..., ge=1)
    expected_container_id: str = Field(..., min_length=1, max_length=256)
    archive_key: str = Field(..., min_length=1, max_length=1024)


class SandboxArchiveDiscardRequest(BaseModel):
    """Exact stopped identity for a deletion that does not upload an archive."""

    request_id: str = Field(..., min_length=1, max_length=128)
    generation: int = Field(..., ge=1)
    expected_container_id: str = Field(..., min_length=1, max_length=256)
    # Lets the sandbox manager prove an already-absent target.
    sandbox_id: str = Field(..., min_length=1, max_length=256)


class SandboxAbsentDiscardRequest(BaseModel):
    """A deletion of a sandbox that never recorded a container."""

    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(..., min_length=1, max_length=128)
    sandbox_id: str = Field(..., min_length=1, max_length=256)
    generation: int = Field(..., ge=1)


class SandboxArchiveCommitRequest(SandboxArchivePrepareRequest):
    """Prepared receipt independently verified by the trusted control plane."""

    sha256: str = Field(..., pattern="^[0-9a-f]{64}$")
    size_bytes: int = Field(..., gt=0, le=MAX_DELETION_ARCHIVE_BYTES)


class SandboxArchivePartRequest(BaseModel):
    """One part's presigned request, bound to the part's length and SHA-256."""

    number: int = Field(..., ge=1, le=MAX_MULTIPART_PARTS)
    #: Who has it can write the part.
    url: str = Field(..., min_length=1, max_length=16384, repr=False)
    headers: dict[
        Annotated[str, Field(min_length=1, max_length=128)],
        Annotated[str, Field(max_length=2048)],
    ] = Field(..., min_length=2, max_length=2)
    expires_in: int = Field(..., ge=1, le=MAX_SIGNED_EXPIRES_S)


class SandboxArchiveUploadRequest(SandboxArchiveCommitRequest):
    """Some of an archive's parts to send, with no S3 credential on the host."""

    upload_id: str = Field(..., min_length=1, max_length=1024)
    parts: list[SandboxArchivePartRequest] = Field(
        ..., min_length=1, max_length=MAX_SIGNED_OPERATIONS
    )


class _Receipt(BaseModel):
    """What the host proves of a step. Strict, because Pydantic would read ``"true"`` or 1 as true."""

    model_config = ConfigDict(strict=True)


#: The S3 uploads of a deletion to drop, with ``None`` for one that cannot be read. A step that was
#: done stays done then, since the host would give the same answer again.
UploadIds = Annotated[list[ProvedText], readable_or(lambda: [None])]


class ProvedState(BaseModel):
    """The part of ``MemberState`` that proves a sandbox to be the one meant, stopped and idle."""

    thread_id: ProvedText = None
    origin_thread_id: ProvedText = None
    sandbox_id: ProvedText = None
    generation: ProvedCount = None
    container_id: ProvedText = None
    docker_status: ProvedText = None
    running: ProvedFlag = None
    group_busy: ProvedFlag = None
    busy: ProvedFlag = None
    terminal_count: ProvedCount = None
    operation_count: ProvedCount = None
    snapshotting: ProvedFlag = None
    archive_request_id: ProvedText = None


class PackedArchive(_Receipt):
    """The archive that the host packed for a request."""

    request_id: str
    container_id: str
    archive_key: str
    sha256: str
    size_bytes: int


class PreparedArchive(PackedArchive):
    """The archive with its parts, for which the control plane signs requests."""

    part_bytes: int
    #: Of each part, in base64.
    part_sha256s: list[str]
    #: The S3 uploads that parts were sent to. None is going on, and the control plane drops them.
    upload_ids: UploadIds = Field(default_factory=list)


class StoredPart(_Receipt):
    """One part that S3 accepted."""

    number: int
    etag: str


class SentParts(PackedArchive):
    """The parts that S3 accepted. One that is missing may be sent again."""

    parts: list[StoredPart]


class ArchivedDeletion(PackedArchive):
    """The container is gone, and its archive is what is left."""

    deleted: bool


class AbortedDeletion(_Receipt):
    """The host dropped what it had packed, and the sandbox can be used again."""

    request_id: str
    container_id: str
    archive_key: str
    aborted: bool
    #: As in :class:`PreparedArchive`.
    upload_ids: UploadIds = Field(default_factory=list)


class DiscardedSandbox(_Receipt):
    """The container is gone, without an archive."""

    request_id: str
    container_id: str
    deleted: bool
    #: As in :class:`PreparedArchive`, of a request that began as one for an archive.
    upload_ids: UploadIds = Field(default_factory=list)


class RemovedContainer(BaseModel):
    """The part of :class:`DiscardedSandbox` that proves which container is gone."""

    request_id: ProvedText = None
    container_id: ProvedText = None
    deleted: ProvedFlag = None


class AbsentSandbox(_Receipt):
    """The host has no container of the sandbox, and creates none for it any more."""

    request_id: str
    sandbox_id: str
    generation: int
    absent: bool


_STEP_REFUSALS: Final = (*CONFLICTS, GONE, INVALID, UNAVAILABLE)

READ_SANDBOX: Final = Call(
    "GET",
    "/shared-sandboxes/{thread_id}",
    request=NoFields,
    answer=MemberState,
    refusals=(*CONFLICTS, GONE, UNAVAILABLE),
    timeout_s=10,
    repeatable=True,
)
PREPARE_ARCHIVE: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/admin-delete/prepare",
    request=SandboxArchivePrepareRequest,
    answer=PreparedArchive,
    refusals=(*_STEP_REFUSALS, TOO_LARGE, NO_ROOM),
    # The host allows the export an hour, then reads it again for its checksums.
    timeout_s=7200,
    # The host keeps what it packed, and a second request waits for a first that still runs.
    repeatable=True,
)
SEND_ARCHIVE: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/admin-delete/upload",
    request=SandboxArchiveUploadRequest,
    answer=SentParts,
    refusals=_STEP_REFUSALS,
    timeout_s=1800,
    # S3 keeps the newest of a part that was sent twice.
    repeatable=True,
)
#: Asked once the archive that S3 has is recorded.
DELETE_ARCHIVED: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/admin-delete/commit",
    request=SandboxArchiveCommitRequest,
    answer=ArchivedDeletion,
    refusals=_STEP_REFUSALS,
    timeout_s=120,
    # Of this step and of those below the host keeps a receipt, and a later attempt at the same
    # deletion sends the same request.
    repeatable=True,
)
ABORT_DELETION: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/admin-delete/abort",
    request=SandboxArchivePrepareRequest,
    answer=AbortedDeletion,
    refusals=_STEP_REFUSALS,
    timeout_s=120,
    repeatable=True,
)
#: Removes a stopped container without an archive.
DISCARD_SANDBOX: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/admin-delete/discard",
    request=SandboxArchiveDiscardRequest,
    answer=DiscardedSandbox,
    refusals=_STEP_REFUSALS,
    timeout_s=120,
    repeatable=True,
)
#: Has the host prove that it has no container of a sandbox, and never create one. A host too old
#: for this answers 404: it could not refuse a late creation.
DISCARD_ABSENT: Final = Call(
    "POST",
    "/shared-sandboxes/{thread_id}/admin-delete/discard-absent",
    request=SandboxAbsentDiscardRequest,
    answer=AbsentSandbox,
    refusals=_STEP_REFUSALS,
    timeout_s=120,
    repeatable=True,
)
