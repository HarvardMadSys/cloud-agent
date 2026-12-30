"""Turn a host's archive operations into exact S3 requests, and decide whether it may make them.

Hosts hold no S3 credential: the control plane signs one request per operation, for one
exact object the host is entitled to now (the signing is
:mod:`cloud_agent.sandbox_archive.archive_signer`). By the object's key:

* *Writes* go to a checkpoint of a sandbox the host holds at that generation, or to the
  environment snapshot it was assigned to build. A host of an earlier release also writes
  lifecycle archives of such a sandbox, in the namespace pinned to the host.
* A checkpoint is *read* only by the host restoring its group under a live lease, at the
  recorded key and version.
* A snapshot is read only by a host running a live attempt that may start from it, at
  its recorded key and version.
* Every read names a version: without one, S3 would serve whatever the key holds now.
* The only *delete* is of a snapshot whose deletion is leased to this host.

The bucket, encryption and expected owner come from the control plane's policy, never
from the host. The conditional write, checksum, length and metadata are checked against
the key and signed in, so S3 refuses a request that drops or changes them.

Sizes are held to the largest any policy allows, not the current policy's: a host
finishes an upload under the revision it began with.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

from cloud_agent.schemas.archive_requests import (
    AbortArchiveMultipartUpload,
    ArchiveHttpMethod,
    ArchiveObjectMetadata,
    CompleteArchiveMultipartUpload,
    CreateArchiveMultipartUpload,
    DeleteArchiveObject,
    GetArchiveObject,
    HeadArchiveObject,
    PutArchiveObject,
    UploadArchivePart,
)
from cloud_agent_shared.sandbox_archive_keys import (
    ArchiveKey,
    object_format,
    parse_archive_key,
    recorded_version_id,
)
from cloud_agent_shared.sandbox_archive_settings import (
    MAX_ARCHIVE_BYTES,
    MAX_MULTIPART_PART_BYTES,
    MAX_SINGLE_UPLOAD_BYTES,
    MIN_MULTIPART_PART_BYTES,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from cloud_agent.schemas.archive_requests import ArchiveOperation
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

Entitlement = Literal["write", "restore", "use", "delete"]

#: The most parts an archive of the largest size takes at the smallest part size.
_MAX_ARCHIVE_PARTS = -(-MAX_ARCHIVE_BYTES // MIN_MULTIPART_PART_BYTES)

_WRITE_ACTIONS = frozenset(
    {
        "head_object",
        "put_object",
        "create_multipart_upload",
        "upload_part",
        "complete_multipart_upload",
        "abort_multipart_upload",
    }
)


class ArchiveRequestRefused(Exception):
    """An operation this host may not have signed; ``reason`` is for the log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class SigningRequest:
    """The SDK call one presigned request is made from."""

    client_method: str
    http_method: ArchiveHttpMethod
    params: dict[str, Any]
    #: Writes that could replace a stored version in place need bucket versioning.
    needs_versioning: bool = False


@dataclass(frozen=True)
class PlannedOperation:
    """One checked operation: its object, what the host must hold, and what to sign."""

    action: str
    target: ArchiveKey
    entitlement: Entitlement
    version_id: str | None
    signing: SigningRequest


def plan_operation(operation: ArchiveOperation, policy: SandboxArchivePolicy) -> PlannedOperation:
    """Check one operation against its key, and name what to sign under the policy.

    Raises:
        ArchiveRequestRefused: The key, the action on it, or a value to sign is not allowed.
    """
    target = parse_archive_key(operation.key)
    if target is None:
        raise ArchiveRequestRefused("the key is not an archive object key")
    entitlement = _entitlement(operation.action, target)
    if entitlement is None:
        raise ArchiveRequestRefused(f"{operation.action} is not allowed on a {target.kind} object")
    signing = _SIGNERS[type(operation)](operation, target, policy)
    return PlannedOperation(
        action=operation.action,
        target=target,
        entitlement=entitlement,
        version_id=getattr(operation, "version_id", None),
        signing=signing,
    )


class _HostEntitlements(Protocol):
    """What this module asks of ``Storage.host_pool``."""

    async def building_snapshot(
        self, *, host: str, owner_sha256: str, snapshot_id: str
    ) -> bool: ...

    async def holds_sandbox(self, *, host: str, sandbox_sha256: str, generation: int) -> bool: ...

    async def restoring_checkpoint(
        self, *, host: str, key: str, version_id: str | None
    ) -> bool: ...

    async def usable_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool: ...

    async def deleting_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool: ...

    async def pin_archive_namespace(self, *, host: str, namespace_sha256: str) -> bool: ...


async def entitlement_refusal(
    access: _HostEntitlements, host: str, planned: PlannedOperation
) -> str | None:
    """Why ``host`` may not make ``planned`` now, or ``None`` when it may; it only reads."""
    target = planned.target
    if planned.entitlement == "write":
        if target.kind == "snapshot":
            if not await access.building_snapshot(
                host=host, owner_sha256=target.owner_sha256, snapshot_id=target.snapshot_id
            ):
                return "this host is not building that environment snapshot"
            return None
        if not await access.holds_sandbox(
            host=host, sandbox_sha256=target.sandbox_sha256, generation=target.generation
        ):
            return "this host does not hold that sandbox at that generation"
        return None
    if planned.entitlement == "restore":
        if not await access.restoring_checkpoint(
            host=host, key=target.key, version_id=planned.version_id
        ):
            return "this host is not restoring from that checkpoint"
        return None
    checks = {"use": access.usable_snapshot, "delete": access.deleting_snapshot}
    if not await checks[planned.entitlement](
        host=host, snapshot_id=target.snapshot_id, key=target.key, version_id=planned.version_id
    ):
        if planned.entitlement == "use":
            return "no live attempt on this host may start from that environment snapshot"
        return "that environment snapshot's deletion is not leased to this host"
    return None


async def first_refusal(
    access: _HostEntitlements, host: str, planned: Sequence[PlannedOperation]
) -> tuple[PlannedOperation, str] | None:
    """The first operation ``host`` may not make, with the reason; ``None`` when it may make all.

    The lifecycle keys' namespace is checked last: the first one a host is granted is

    recorded, so a refused request must record none.
    """
    checked: set[tuple[str, str, str | None]] = set()
    for operation in planned:
        identity = (operation.entitlement, operation.target.key, operation.version_id)
        if identity in checked:
            continue
        reason = await entitlement_refusal(access, host, operation)
        if reason is not None:
            return operation, reason
        checked.add(identity)
    return await _namespace_refusal(access, host, planned)


async def _namespace_refusal(
    access: _HostEntitlements, host: str, planned: Sequence[PlannedOperation]
) -> tuple[PlannedOperation, str] | None:
    """Hold a granted batch's lifecycle keys to the host's one namespace, recording a first."""
    # COMPAT(remove-after=2027-01-31): hosts of earlier releases took an archive before a new
    # chat's first prompt and at each stop. Later ones write no lifecycle key.
    lifecycle = [operation for operation in planned if operation.target.kind == "lifecycle"]
    if not lifecycle:
        return None
    namespace = lifecycle[0].target.namespace_sha256
    for operation in lifecycle:
        if operation.target.namespace_sha256 != namespace:
            return operation, "the batch names more than one namespace"
    if not await access.pin_archive_namespace(host=host, namespace_sha256=namespace):
        return lifecycle[0], "the key names a namespace other than this host's"
    return None


def _entitlement(action: str, target: ArchiveKey) -> Entitlement | None:
    if action in _WRITE_ACTIONS:
        return "write"
    if action == "get_object" and target.kind == "checkpoint":
        return "restore"
    if action == "get_object" and target.kind == "snapshot":
        return "use"
    if action == "delete_object" and target.kind == "snapshot":
        return "delete"
    return None


def _object(policy: SandboxArchivePolicy, target: ArchiveKey) -> dict[str, Any]:
    """The bucket and key of every request, and the owner S3 must find the bucket under."""
    owner = (
        {"ExpectedBucketOwner": policy.expected_bucket_owner}
        if policy.expected_bucket_owner
        else {}
    )
    return {"Bucket": policy.bucket, "Key": target.key, **owner}


def _encryption(policy: SandboxArchivePolicy) -> dict[str, str]:
    if policy.kms_key_arn:
        return {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": policy.kms_key_arn}
    return {"ServerSideEncryption": "AES256"}


def _write_condition(if_none_match: bool, target: ArchiveKey) -> dict[str, str]:
    """An object written once is written only if absent; a final stop replaces the last."""
    if if_none_match != target.immutable:
        raise ArchiveRequestRefused(
            "an object written once must be written only if absent, and only such an object"
        )
    return {"IfNoneMatch": "*"} if target.immutable else {}


def _metadata(
    metadata: ArchiveObjectMetadata,
    content_type: str,
    target: ArchiveKey,
    *,
    size: int | None,
) -> dict[str, str]:
    expected_type, archive_format = object_format(target.phase)
    if content_type != expected_type:
        raise ArchiveRequestRefused("the content type does not match the object")
    if metadata.archive_phase != target.phase or metadata.archive_format != archive_format:
        raise ArchiveRequestRefused("the metadata names another phase or format than the key")
    declared = int(metadata.archive_size_bytes)
    if declared > MAX_ARCHIVE_BYTES:
        raise ArchiveRequestRefused("the object is larger than any archive")
    if size is not None and declared != size:
        raise ArchiveRequestRefused("the metadata's size is not the request's length")
    return metadata.model_dump(by_alias=True)


def _head(operation: Any, target: ArchiveKey, policy: SandboxArchivePolicy) -> SigningRequest:
    return SigningRequest("head_object", "HEAD", _object(policy, target))


def _get(
    operation: GetArchiveObject, target: ArchiveKey, policy: SandboxArchivePolicy
) -> SigningRequest:
    if not recorded_version_id(operation.version_id):
        raise ArchiveRequestRefused("a read must name the object version recorded for it")
    params = {**_object(policy, target), "VersionId": operation.version_id}
    if operation.range is not None:
        start, _, end = operation.range.removeprefix("bytes=").partition("-")
        if int(start) > int(end) or int(end) >= MAX_ARCHIVE_BYTES:
            raise ArchiveRequestRefused("the range is outside any archive object")
        params["Range"] = operation.range
    if operation.if_match is not None:
        params["IfMatch"] = operation.if_match
    return SigningRequest("get_object", "GET", params)


def _put(
    operation: PutArchiveObject, target: ArchiveKey, policy: SandboxArchivePolicy
) -> SigningRequest:
    if operation.content_length > MAX_SINGLE_UPLOAD_BYTES:
        raise ArchiveRequestRefused("an object this large is uploaded in parts")
    metadata = _metadata(
        operation.metadata, operation.content_type, target, size=operation.content_length
    )
    digest = base64.b64encode(bytes.fromhex(metadata["archive-sha256"])).decode("ascii")
    if operation.checksum_sha256 != digest:
        raise ArchiveRequestRefused("the checksum is not the SHA-256 the metadata names")
    return SigningRequest(
        "put_object",
        "PUT",
        {
            **_object(policy, target),
            "ContentType": operation.content_type,
            "Metadata": metadata,
            **_encryption(policy),
            **_write_condition(operation.if_none_match, target),
            "ContentLength": operation.content_length,
            "ChecksumAlgorithm": "SHA256",
            "ChecksumSHA256": operation.checksum_sha256,
        },
        needs_versioning=True,
    )


def _create(
    operation: CreateArchiveMultipartUpload, target: ArchiveKey, policy: SandboxArchivePolicy
) -> SigningRequest:
    metadata = _metadata(operation.metadata, operation.content_type, target, size=None)
    return SigningRequest(
        "create_multipart_upload",
        "POST",
        {
            **_object(policy, target),
            "ContentType": operation.content_type,
            "Metadata": metadata,
            **_encryption(policy),
            "ChecksumAlgorithm": "SHA256",
        },
        needs_versioning=True,
    )


def _part(
    operation: UploadArchivePart, target: ArchiveKey, policy: SandboxArchivePolicy
) -> SigningRequest:
    if operation.content_length > MAX_MULTIPART_PART_BYTES:
        raise ArchiveRequestRefused("the part is larger than any part size")
    if operation.part_number > _MAX_ARCHIVE_PARTS:
        raise ArchiveRequestRefused("the part lies past the largest archive")
    return SigningRequest(
        "upload_part",
        "PUT",
        {
            **_object(policy, target),
            "UploadId": operation.upload_id,
            "PartNumber": operation.part_number,
            "ContentLength": operation.content_length,
            "ChecksumAlgorithm": "SHA256",
            "ChecksumSHA256": operation.checksum_sha256,
        },
    )


def _complete(
    operation: CompleteArchiveMultipartUpload, target: ArchiveKey, policy: SandboxArchivePolicy
) -> SigningRequest:
    # The part list is the body, which a presigned request does not sign. S3 assembles only parts of
    # this upload id, each under its own signed checksum.
    return SigningRequest(
        "complete_multipart_upload",
        "POST",
        {
            **_object(policy, target),
            "UploadId": operation.upload_id,
            **_write_condition(operation.if_none_match, target),
        },
        needs_versioning=True,
    )


def _abort(
    operation: AbortArchiveMultipartUpload, target: ArchiveKey, policy: SandboxArchivePolicy
) -> SigningRequest:
    return SigningRequest(
        "abort_multipart_upload",
        "DELETE",
        {**_object(policy, target), "UploadId": operation.upload_id},
    )


def _delete(
    operation: DeleteArchiveObject, target: ArchiveKey, policy: SandboxArchivePolicy
) -> SigningRequest:
    params = _object(policy, target)
    if operation.version_id is not None:
        params["VersionId"] = operation.version_id
    return SigningRequest("delete_object", "DELETE", params)


_SIGNERS: dict[type, Callable[[Any, ArchiveKey, SandboxArchivePolicy], SigningRequest]] = {
    HeadArchiveObject: _head,
    GetArchiveObject: _get,
    PutArchiveObject: _put,
    CreateArchiveMultipartUpload: _create,
    UploadArchivePart: _part,
    CompleteArchiveMultipartUpload: _complete,
    AbortArchiveMultipartUpload: _abort,
    DeleteArchiveObject: _delete,
}
