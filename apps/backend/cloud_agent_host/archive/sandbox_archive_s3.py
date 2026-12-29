"""Bounded S3 storage for compressed sandbox archives.

The sandbox manager is the trust boundary: a sandbox never receives the S3 client. Object names are
generated here, and a key read back or deleted is checked against them. Nothing lists the bucket.
Bodies are read only to restore a checkpoint or load an environment snapshot, at the recorded
version, and the only delete removes an environment snapshot's object.

The client holds no S3 credential: the control plane signs each request
(:mod:`cloud_agent_host.archive.sandbox_archive_presigned`), and confirms that the bucket keeps
object versions before it signs a write.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import os
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import nullcontext
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, BinaryIO, Final, Literal, Protocol, cast

from cloud_agent_host.archive.sandbox_archive_ranges import (
    RANGED_DOWNLOAD_MIN_BYTES,
    RangeMismatch,
    RangeTruncated,
    download_ranges,
    empty_file,
    planned_ranges,
)
from cloud_agent_shared.environment_snapshots import snapshot_object_key
from cloud_agent_shared.log_context import carry
from cloud_agent_shared.sandbox_archive_keys import (
    IMMUTABLE_PHASES,
    checkpoint_object_key,
    object_format,
    parse_archive_key,
)
from cloud_agent_shared.sandbox_archive_settings import (
    MAX_ARCHIVE_BYTES,
    MAX_MULTIPART_PARTS,
    SANDBOX_ARCHIVE_PREFIX,
    SandboxArchivePolicy,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from concurrent.futures import Future
    from contextlib import AbstractContextManager

    from cloud_agent_host.archive.running_retry import RunningRetry

S3_CONNECT_TIMEOUT_S: Final = 5
S3_READ_TIMEOUT_S: Final = 30
S3_TOTAL_MAX_ATTEMPTS: Final = 2
S3_INITIAL_CONFLICT_MAX_ATTEMPTS: Final = 3

ArchivePhase = Literal["initial", "final", "checkpoint"]
_DOWNLOAD_CHUNK_BYTES: Final = 1024 * 1024
# Parts of one multipart upload in flight at once. Each stays in memory until S3 answers it: 64 MiB
# at the default part size, 512 MiB at the largest.
_PART_UPLOAD_WORKERS: Final = 8
_SHA256_RE: Final = re.compile(r"[0-9a-f]{64}")
_MAX_IDENTITY_BYTES: Final = 1024


class SandboxArchiveConfigError(ValueError):
    """The host's sandbox-archive destination is incomplete or unsafe."""


class SandboxArchiveUploadError(RuntimeError):
    """A sandbox archive could not be uploaded without violating its bounds."""


class SandboxArchiveDeadlineExceeded(SandboxArchiveUploadError):
    """The caller's archive work deadline has elapsed."""


class SandboxArchiveDownloadError(RuntimeError):
    """A checkpoint object could not be read back exactly as recorded."""


class SandboxArchiveDownloadCut(SandboxArchiveDownloadError):
    """The connection ended early, so the object itself may still be as recorded."""


class SandboxArchiveAlreadyExists(SandboxArchiveUploadError):
    """The object's key already holds the exact same archive."""

    def __init__(self, *, bucket: str, key: str) -> None:
        self.bucket = bucket
        self.key = key
        super().__init__(f"initial sandbox archive already exists at s3://{bucket}/{key}")


class S3ArchiveClient(Protocol):
    """The calls the uploader makes, with boto3's S3 client's names and answers.

    A client that signs requests ahead may also offer ``planned(calls)`` (see :func:`_planned`), and
    one that can break off a body it is sending ``until(stopped)``.
    """

    def close(self) -> None:
        """Release the client's connections; its giver calls this, never an uploader."""

    def head_object(self, **kwargs: Any) -> Mapping[str, Any]:
        """Read one object's metadata."""

    def get_object(self, **kwargs: Any) -> Mapping[str, Any]:
        """Read one object version, or a range of it."""

    def put_object(self, **kwargs: Any) -> Mapping[str, Any]:
        """Upload one object in a single request."""

    def create_multipart_upload(self, **kwargs: Any) -> Mapping[str, Any]:
        """Begin a multipart object upload."""

    def upload_part(self, **kwargs: Any) -> Mapping[str, Any]:
        """Upload one numbered part of a multipart upload."""

    def complete_multipart_upload(self, **kwargs: Any) -> Mapping[str, Any]:
        """Commit all uploaded parts as one object."""

    def abort_multipart_upload(self, **kwargs: Any) -> Mapping[str, Any]:
        """Discard a multipart upload that did not complete."""

    def delete_object(self, **kwargs: Any) -> Mapping[str, Any]:
        """Delete one exact object version."""


def archive_destination(policy: SandboxArchivePolicy) -> SandboxArchivePolicy:
    """The enabled policy an uploader serves, without the access key it may carry.

    The control plane signs every request, so the key is never used here, and a
    live policy equals the same one read back from a marker, which has no key.
    """
    if not policy.enabled:
        raise SandboxArchiveConfigError("sandbox archive policy is disabled")
    return replace(policy, aws_access_key_id="", aws_secret_access_key="")


@dataclass(frozen=True)
class SandboxArchiveReceipt:
    """Integrity and S3 identity of a completed archive upload."""

    phase: ArchivePhase
    bucket: str
    key: str
    size: int
    sha256: str
    version_id: str | None


class SandboxArchiveS3Uploader:
    """Write compressed sandbox archives to the fixed, KMS-protected prefix."""

    def __init__(
        self,
        config: SandboxArchivePolicy,
        *,
        client: S3ArchiveClient | None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Send every request through ``client``, which stays its giver's to close."""
        if client is None:
            raise SandboxArchiveConfigError("sandbox archives need an S3 client")
        self.config = config
        self._client: S3ArchiveClient | None = client
        self._client_lock = threading.Lock()
        self._clock = clock
        self._retry: RunningRetry | None = None

    def giving_way(self, retry: RunningRetry) -> SandboxArchiveS3Uploader:
        """This uploader, for the uploads of a ``retry`` that may be told to stop.

        Told so, it begins no further request but the one that ends its multipart upload.
        """
        uploader = copy.copy(self)
        uploader._retry = retry
        until = getattr(uploader._client, "until", None)
        if until is not None:
            uploader._client = until(lambda: retry.abandoned)
        return uploader

    def close(self) -> None:
        """Make no further request; the client itself is left open for its giver."""
        with self._client_lock:
            self._client = None

    def upload(
        self,
        *,
        namespace: str,
        sandbox_id: str,
        generation: int,
        phase: ArchivePhase,
        body: BinaryIO,
        size: int,
        sha256: str,
        deadline: float | None = None,
    ) -> SandboxArchiveReceipt:
        """Upload exactly ``size`` bytes with transfer and application checksums."""
        return self._upload_object(
            key=self._lifecycle_key(namespace, sandbox_id, generation, phase),
            phase=phase,
            body=body,
            size=size,
            sha256=sha256,
            deadline=deadline,
        )

    @staticmethod
    def _lifecycle_key(
        namespace: str, sandbox_id: str, generation: int, phase: ArchivePhase
    ) -> str:
        return lifecycle_object_key(
            namespace_sha256=_identity_hash("namespace", namespace),
            sandbox_sha256=_identity_hash("sandbox id", sandbox_id),
            generation=generation,
            phase=phase,
        )

    def upload_checkpoint(
        self,
        *,
        sandbox_id: str,
        generation: int,
        checkpoint_id: str,
        body: BinaryIO,
        size: int,
        sha256: str,
        deadline: float | None = None,
    ) -> SandboxArchiveReceipt:
        """Write one immutable checkpoint, treating an identical retry as success."""
        try:
            key = checkpoint_object_key(
                sandbox_id=sandbox_id,
                generation=generation,
                checkpoint_id=checkpoint_id,
            )
        except ValueError as exc:
            raise SandboxArchiveUploadError(str(exc)) from exc
        return self._put_once(
            key=key,
            body=body,
            size=size,
            sha256=sha256,
            deadline=deadline,
            what="sandbox checkpoint",
        )

    def download_checkpoint(
        self,
        *,
        sandbox_id: str,
        key: str,
        version_id: str | None,
        size: int,
        sha256: str,
        output: BinaryIO,
        deadline: float | None = None,
    ) -> None:
        """Copy one checkpoint object into ``output``, exactly as its receipt describes it.

        A missing, replaced or truncated object fails here rather than reaching ``docker load``.
        """
        parsed = parse_archive_key(key)
        if (
            parsed is None
            or parsed.kind != "checkpoint"
            or parsed.sandbox_sha256 != _identity_hash("sandbox id", sandbox_id)
        ):
            raise SandboxArchiveDownloadError("sandbox checkpoint key does not name this sandbox")
        try:
            self._download_exact(
                key=key,
                version_id=version_id,
                size=size,
                sha256=sha256,
                output=output,
                deadline=deadline,
                what="sandbox checkpoint",
            )
        except Exception as exc:
            # Any other refusal, a missing bucket's among them, may be about this host's access.
            if _refusal(exc)[0] in {"NoSuchKey", "NoSuchVersion"}:
                raise SandboxArchiveDownloadError(
                    "sandbox checkpoint object is no longer stored"
                ) from exc
            raise

    def _download_exact(
        self,
        *,
        key: str,
        version_id: str | None,
        size: int,
        sha256: str,
        output: BinaryIO,
        deadline: float | None,
        what: str,
    ) -> None:
        """Stream one object version, refusing any size or digest its record does not give."""
        self._check_deadline(deadline)
        # Not the policy's limit, which may have been lowered since the object was stored.
        _validate_upload_size(size, maximum=MAX_ARCHIVE_BYTES)
        _validate_sha256(sha256)
        arguments: dict[str, Any] = self._object_arguments(key)
        if version_id:
            arguments["VersionId"] = version_id
        client = self._get_client()
        fd = empty_file(output)
        if fd is not None and size >= RANGED_DOWNLOAD_MIN_BYTES:
            # An unpinned download's later ranges carry the first one's ETag, so they cannot be
            # planned.
            ranges = planned_ranges(size) if version_id else []
            try:
                with _planned(
                    client, [("get_object", {**arguments, "Range": span}) for span in ranges]
                ):
                    download_ranges(
                        partial(client.get_object, **arguments),
                        fd=fd,
                        size=size,
                        sha256=sha256,
                        pinned=bool(version_id),
                        check_deadline=partial(self._check_deadline, deadline),
                        what=what,
                    )
            except RangeTruncated as exc:
                raise SandboxArchiveDownloadCut(str(exc)) from None
            except RangeMismatch as exc:
                raise SandboxArchiveDownloadError(str(exc)) from None
            return
        response = client.get_object(**arguments)
        body = response.get("Body")
        if body is None or response.get("ContentLength") not in (None, size):
            raise SandboxArchiveDownloadError(f"{what} object has the wrong size")
        hasher = hashlib.sha256()
        copied = 0
        try:
            while True:
                self._check_deadline(deadline)
                chunk = body.read(min(_DOWNLOAD_CHUNK_BYTES, size - copied + 1))
                if not chunk:
                    break
                copied += len(chunk)
                if copied > size:
                    raise SandboxArchiveDownloadError(f"{what} object is larger than its receipt")
                hasher.update(chunk)
                output.write(chunk)
        finally:
            body.close()
        if copied != size:
            raise SandboxArchiveDownloadCut(f"{what} object is shorter than its receipt")
        if hasher.hexdigest() != sha256:
            raise SandboxArchiveDownloadError(f"{what} object does not match its digest")

    def upload_environment_snapshot(
        self,
        *,
        owner: str,
        snapshot_id: str,
        body: BinaryIO,
        size: int,
        sha256: str,
        deadline: float | None = None,
    ) -> SandboxArchiveReceipt:
        """Write one immutable installation snapshot under its owner's key."""
        try:
            key = snapshot_object_key(owner, snapshot_id)
        except ValueError as exc:
            raise SandboxArchiveUploadError(str(exc)) from None
        return self._put_once(
            key=key,
            body=body,
            size=size,
            sha256=sha256,
            deadline=deadline,
            what="environment snapshot",
        )

    def download_environment_snapshot(
        self,
        *,
        owner: str,
        snapshot_id: str,
        key: str,
        version_id: str | None,
        size: int,
        sha256: str,
        output: BinaryIO,
        deadline: float | None = None,
    ) -> None:
        """Copy one snapshot object into ``output``, exactly as its record describes it."""
        if key != _snapshot_key(owner, snapshot_id):
            raise SandboxArchiveDownloadError("environment snapshot key does not name its owner")
        self._download_exact(
            key=key,
            version_id=version_id,
            size=size,
            sha256=sha256,
            output=output,
            deadline=deadline,
            what="environment snapshot",
        )

    def delete_environment_snapshot(
        self, *, owner: str, snapshot_id: str, key: str, version_id: str | None
    ) -> None:
        """Delete one snapshot object, its exact version when the record names one."""
        if key != _snapshot_key(owner, snapshot_id):
            raise SandboxArchiveUploadError("environment snapshot key does not name its owner")
        arguments = self._object_arguments(key)
        if version_id:
            arguments["VersionId"] = version_id
        self._get_client().delete_object(**arguments)

    def _put_once(
        self,
        *,
        key: str,
        body: BinaryIO,
        size: int,
        sha256: str,
        deadline: float | None,
        what: str,
    ) -> SandboxArchiveReceipt:
        """Write an object whose key names a fresh id, treating an identical retry as success.

        An existing object under such a key can only be this capture's own earlier write whose
        response was lost. Its bytes must match exactly; the receipt then comes from its metadata.
        """
        try:
            return self._upload_object(
                key=key,
                phase="checkpoint",
                body=body,
                size=size,
                sha256=sha256,
                deadline=deadline,
            )
        except SandboxArchiveAlreadyExists:
            self._check_deadline(deadline)
            existing = self._get_client().head_object(**self._object_arguments(key))
            self._check_deadline(deadline)
            if not self._matching_initial_head(
                existing, size=size, digest=sha256, phase="checkpoint"
            ):
                raise SandboxArchiveUploadError(
                    f"existing {what} does not match this retry"
                ) from None
            return self._receipt(
                phase="checkpoint",
                key=key,
                size=size,
                sha256=sha256,
                response=existing,
            )

    def _upload_object(
        self,
        *,
        key: str,
        phase: ArchivePhase,
        body: BinaryIO,
        size: int,
        sha256: str,
        deadline: float | None,
    ) -> SandboxArchiveReceipt:
        """Upload one validated object, retrying only bounded write conflicts."""
        self._check_deadline(deadline)
        _validate_upload_size(size, maximum=self.config.max_archive_bytes)
        _validate_sha256(sha256)
        body_start = body.tell()
        part_count = (size + self.config.multipart_part_bytes - 1) // (
            self.config.multipart_part_bytes
        )
        if part_count > MAX_MULTIPART_PARTS:
            raise SandboxArchiveUploadError(
                f"archive would require more than {MAX_MULTIPART_PARTS} multipart chunks"
            )
        attempts = S3_INITIAL_CONFLICT_MAX_ATTEMPTS if phase in IMMUTABLE_PHASES else 1
        upload = (
            self._single_upload
            if size <= self.config.multipart_threshold_bytes
            else self._multipart_upload
        )
        for attempt in range(1, attempts + 1):
            try:
                return upload(
                    phase=phase,
                    body=body,
                    size=size,
                    key=key,
                    expected_digest=sha256,
                    deadline=deadline,
                )
            except Exception as exc:
                # 409: a concurrent operation on the key. AWS requires PutObject
                # to be retried, and a multipart upload to be begun again whole.
                if not is_sandbox_archive_conditional_conflict(exc) or attempt == attempts:
                    raise
                self._check_deadline(deadline)
                body.seek(body_start)
        raise AssertionError("unreachable S3 archive retry state")

    def initial_exists(
        self,
        *,
        namespace: str,
        sandbox_id: str,
        generation: int,
        size: int,
        sha256: str,
        deadline: float | None = None,
    ) -> bool:
        """Return whether the exact immutable baseline is already in S3.

        It recovers a committed initial write whose response was lost. A missing key returns
        ``False``; an object that is not this baseline raises.
        """
        self._check_deadline(deadline)
        _validate_upload_size(size, maximum=self.config.max_archive_bytes)
        _validate_sha256(sha256)
        key = self._lifecycle_key(namespace, sandbox_id, generation, "initial")
        try:
            existing = self._get_client().head_object(**self._object_arguments(key))
            self._check_deadline(deadline)
        except Exception as exc:
            self._check_deadline(deadline)
            if _is_not_found(exc):
                return False
            raise
        if not self._matching_initial_head(existing, size=size, digest=sha256):
            raise SandboxArchiveUploadError(
                "existing initial sandbox archive does not match its prepared marker"
            )
        return True

    def _check_deadline(self, deadline: float | None) -> None:
        if self._retry is not None:
            self._retry.require()
        _check_deadline(deadline, self._clock)

    def _get_client(self) -> S3ArchiveClient:
        with self._client_lock:
            if self._client is None:
                raise SandboxArchiveUploadError("sandbox archive S3 uploader is closed")
            return self._client

    def _object_arguments(self, key: str) -> dict[str, Any]:
        """Name one object, and the account that must own its bucket when the policy says."""
        arguments = {"Bucket": self.config.bucket, "Key": key}
        if self.config.expected_bucket_owner:
            arguments["ExpectedBucketOwner"] = self.config.expected_bucket_owner
        return arguments

    def _encryption_arguments(self) -> dict[str, str]:
        if self.config.kms_key_arn:
            return {
                "ServerSideEncryption": "aws:kms",
                "SSEKMSKeyId": self.config.kms_key_arn,
            }
        return {"ServerSideEncryption": "AES256"}

    def _base_object_arguments(
        self,
        *,
        key: str,
        phase: ArchivePhase,
        size: int,
        digest: str,
    ) -> dict[str, Any]:
        content_type, archive_format = object_format(phase)
        return {
            **self._object_arguments(key),
            "ContentType": content_type,
            "Metadata": {
                "archive-phase": phase,
                "archive-format": archive_format,
                "archive-size-bytes": str(size),
                "archive-sha256": digest,
            },
            **self._encryption_arguments(),
        }

    def _single_upload(
        self,
        *,
        phase: ArchivePhase,
        body: BinaryIO,
        size: int,
        key: str,
        expected_digest: str,
        deadline: float | None,
    ) -> SandboxArchiveReceipt:
        payload = _read_exact(body, size, check=partial(self._check_deadline, deadline))
        _require_eof(body)
        digest = hashlib.sha256(payload).digest()
        if digest.hex() != expected_digest:
            raise SandboxArchiveUploadError("sandbox archive SHA-256 changed before upload")
        checksum = base64.b64encode(digest).decode("ascii")
        try:
            self._check_deadline(deadline)
            response = self._get_client().put_object(
                **self._base_object_arguments(
                    key=key,
                    phase=phase,
                    size=size,
                    digest=expected_digest,
                ),
                **_initial_write_condition(phase),
                Body=payload,
                ContentLength=size,
                ChecksumAlgorithm="SHA256",
                ChecksumSHA256=checksum,
            )
            self._check_deadline(deadline)
        except Exception as exc:
            self._check_deadline(deadline)
            self._raise_if_matching_initial(
                exc,
                phase=phase,
                key=key,
                size=size,
                digest=expected_digest,
                deadline=deadline,
            )
            raise
        _require_checksum(response, checksum, "")
        return self._receipt(
            phase=phase,
            key=key,
            size=size,
            sha256=expected_digest,
            response=response,
        )

    def _multipart_upload(
        self,
        *,
        phase: ArchivePhase,
        body: BinaryIO,
        size: int,
        key: str,
        expected_digest: str,
        deadline: float | None,
    ) -> SandboxArchiveReceipt:
        client = self._get_client()
        source = _PartReader(body)
        checksums = self._part_checksums(
            source, size=size, expected_digest=expected_digest, deadline=deadline
        )
        self._check_deadline(deadline)
        created = client.create_multipart_upload(
            **self._base_object_arguments(
                key=key,
                phase=phase,
                size=size,
                digest=expected_digest,
            ),
            ChecksumAlgorithm="SHA256",
        )
        upload_id = _required_response_string(created, "UploadId")
        completed = False
        try:
            plan = self._upload_plan(key, upload_id, phase=phase, checksums=checksums, size=size)
            with _planned(client, plan):
                self._check_deadline(deadline)
                parts = self._upload_parts(
                    client,
                    key=key,
                    upload_id=upload_id,
                    source=source,
                    checksums=checksums,
                    size=size,
                    deadline=deadline,
                )
                try:
                    self._check_deadline(deadline)
                    response = client.complete_multipart_upload(
                        **self._object_arguments(key),
                        UploadId=upload_id,
                        MultipartUpload={"Parts": parts},
                        **_initial_write_condition(phase),
                    )
                    # A committed upload cannot be aborted, even when the response arrives late.
                    completed = True
                    self._check_deadline(deadline)
                except Exception as exc:
                    self._check_deadline(deadline)
                    self._raise_if_matching_initial(
                        exc,
                        phase=phase,
                        key=key,
                        size=size,
                        digest=expected_digest,
                        deadline=deadline,
                    )
                    raise
            return self._receipt(
                phase=phase,
                key=key,
                size=size,
                sha256=expected_digest,
                response=response,
            )
        except BaseException:
            # Preserve the failure that made the archive incomplete, and make no
            # request past the deadline: a bucket lifecycle rule reaps the rest.
            if not completed:
                with contextlib.suppress(Exception):
                    _check_deadline(deadline, self._clock)
                    client.abort_multipart_upload(**self._object_arguments(key), UploadId=upload_id)
            raise

    def _part_checksums(
        self,
        source: _PartReader,
        *,
        size: int,
        expected_digest: str,
        deadline: float | None,
    ) -> list[str]:
        """Each part's SHA-256 checksum, from one read of the body before the upload begins.

        A client that signs ahead signs many parts' checksums at once. The same read refuses a body
        unlike its digest or declared size before S3 is asked for anything.
        """
        part_bytes = self.config.multipart_part_bytes
        digest = hashlib.sha256()
        checksums: list[str] = []
        for offset in range(0, size, part_bytes):
            self._check_deadline(deadline)
            chunk = source.read(offset, min(part_bytes, size - offset))
            digest.update(chunk)
            checksums.append(_checksum(chunk))
        source.require_end(size)
        if digest.hexdigest() != expected_digest:
            raise SandboxArchiveUploadError("sandbox archive SHA-256 changed before upload")
        return checksums

    def _upload_plan(
        self,
        key: str,
        upload_id: str,
        *,
        phase: ArchivePhase,
        checksums: Sequence[str],
        size: int,
    ) -> list[tuple[str, dict[str, Any]]]:
        """The parts and the completion an upload is about to send, as they will be called."""
        part_bytes = self.config.multipart_part_bytes
        upload = {**self._object_arguments(key), "UploadId": upload_id}
        calls: list[tuple[str, dict[str, Any]]] = [
            (
                "upload_part",
                {
                    **upload,
                    "PartNumber": number,
                    "ContentLength": min(part_bytes, size - (number - 1) * part_bytes),
                    "ChecksumSHA256": checksum,
                },
            )
            for number, checksum in enumerate(checksums, start=1)
        ]
        calls.append(("complete_multipart_upload", {**upload, **_initial_write_condition(phase)}))
        return calls

    def _upload_parts(
        self,
        client: S3ArchiveClient,
        *,
        key: str,
        upload_id: str,
        source: _PartReader,
        checksums: Sequence[str],
        size: int,
        deadline: float | None,
    ) -> list[dict[str, object]]:
        """Send the body as numbered parts, several at once; return them in order.

        Each worker reads its own part by offset, and sends it only if it still has the checksum
        read before the upload began. After a failure no further part starts, and the ones in flight
        finish before this raises, so an abort never races a part upload.
        """
        part_bytes = self.config.multipart_part_bytes
        stop = threading.Event()
        uploaded: list[dict[str, object]] = []
        in_flight: set[Future[dict[str, object]]] = set()

        def settle(until: str) -> None:
            nonlocal in_flight
            done, in_flight = wait(in_flight, return_when=until)
            uploaded.extend(future.result() for future in done)

        with ThreadPoolExecutor(
            max_workers=_PART_UPLOAD_WORKERS, thread_name_prefix="sandbox-archive-part"
        ) as pool:
            try:
                for number, offset in enumerate(range(0, size, part_bytes), start=1):
                    if len(in_flight) >= _PART_UPLOAD_WORKERS:
                        settle(FIRST_COMPLETED)
                    self._check_deadline(deadline)
                    in_flight.add(
                        pool.submit(
                            carry(self._send_part),
                            client,
                            key=key,
                            upload_id=upload_id,
                            number=number,
                            read=partial(source.read, offset, min(part_bytes, size - offset)),
                            checksum=checksums[number - 1],
                            deadline=deadline,
                            stop=stop,
                        )
                    )
                source.require_end(size)
                while in_flight:
                    settle(FIRST_EXCEPTION)
            except BaseException:
                stop.set()
                raise
        return sorted(uploaded, key=lambda part: cast("int", part["PartNumber"]))

    def _send_part(
        self,
        client: S3ArchiveClient,
        *,
        key: str,
        upload_id: str,
        number: int,
        read: Callable[[], bytes],
        checksum: str,
        deadline: float | None,
        stop: threading.Event,
    ) -> dict[str, object]:
        """Read one part, then send it if it is the part planned."""
        chunk = read()
        if _checksum(chunk) != checksum:
            raise SandboxArchiveUploadError(f"sandbox archive part {number} changed before upload")
        if stop.is_set():
            raise SandboxArchiveUploadError("sandbox archive multipart upload already failed")
        self._check_deadline(deadline)
        uploaded = client.upload_part(
            **self._object_arguments(key),
            UploadId=upload_id,
            PartNumber=number,
            Body=chunk,
            ContentLength=len(chunk),
            ChecksumAlgorithm="SHA256",
            ChecksumSHA256=checksum,
        )
        self._check_deadline(deadline)
        _require_checksum(uploaded, checksum, f" for part {number}")
        return {
            "ETag": _required_response_string(uploaded, "ETag"),
            "PartNumber": number,
            "ChecksumSHA256": checksum,
        }

    def _raise_if_matching_initial(
        self,
        exc: Exception,
        *,
        phase: ArchivePhase,
        key: str,
        size: int,
        digest: str,
        deadline: float | None,
    ) -> None:
        """Turn a refusal of an earlier write's repeat into success, for a byte-identical object.

        Either S3 found the object (412), or it no longer has the upload that a completion names.
        That upload may have become the object, when S3's answer to an earlier completion was lost.
        """
        unknown_upload = _is_unknown_upload(exc)
        if phase not in IMMUTABLE_PHASES or not (unknown_upload or _is_precondition_failure(exc)):
            return
        self._check_deadline(deadline)
        try:
            existing = self._get_client().head_object(**self._object_arguments(key))
        except Exception as missing:
            # S3 answers 403 for a missing object when the policy does not allow s3:ListBucket.
            if unknown_upload and (_is_not_found(missing) or 403 in _refusal(missing)):
                return
            raise
        self._check_deadline(deadline)
        if not self._matching_initial_head(existing, size=size, digest=digest, phase=phase):
            raise SandboxArchiveUploadError(
                f"existing {phase} sandbox archive does not match this retry"
            ) from exc
        raise SandboxArchiveAlreadyExists(bucket=self.config.bucket, key=key) from exc

    def _matching_initial_head(
        self,
        existing: Mapping[str, Any],
        *,
        size: int,
        digest: str,
        phase: ArchivePhase = "initial",
    ) -> bool:
        metadata = existing.get("Metadata")
        try:
            _required_version_id(existing)
        except SandboxArchiveUploadError:
            return False
        content_type, archive_format = object_format(phase)
        return (
            isinstance(metadata, dict)
            and metadata.get("archive-phase") == phase
            and metadata.get("archive-format") == archive_format
            and metadata.get("archive-size-bytes") == str(size)
            and metadata.get("archive-sha256") == digest
            and existing.get("ContentLength") == size
            and existing.get("ContentType") == content_type
            and (
                existing.get("ServerSideEncryption") == "aws:kms"
                and existing.get("SSEKMSKeyId") == self.config.kms_key_arn
                if self.config.kms_key_arn
                else existing.get("ServerSideEncryption") == "AES256"
            )
        )

    def _receipt(
        self,
        *,
        phase: ArchivePhase,
        key: str,
        size: int,
        sha256: str,
        response: Mapping[str, Any],
    ) -> SandboxArchiveReceipt:
        return SandboxArchiveReceipt(
            phase=phase,
            bucket=self.config.bucket,
            key=key,
            size=size,
            sha256=sha256,
            # Without a version nothing proves that replacing the deterministic final key kept the
            # previous stop.
            version_id=_required_version_id(response),
        )


def _identity_hash(name: str, value: str) -> str:
    encoded = value.encode("utf-8")
    if not encoded or len(encoded) > _MAX_IDENTITY_BYTES:
        raise SandboxArchiveUploadError(
            f"sandbox archive {name} must contain 1 to {_MAX_IDENTITY_BYTES} UTF-8 bytes"
        )
    return hashlib.sha256(encoded).hexdigest()


def _validate_sha256(value: str) -> None:
    if _SHA256_RE.fullmatch(value) is None:
        raise SandboxArchiveUploadError(
            "sandbox archive SHA-256 must be 64 lowercase hexadecimal characters"
        )


def _initial_write_condition(phase: ArchivePhase) -> dict[str, str]:
    return {"IfNoneMatch": "*"} if phase in IMMUTABLE_PHASES else {}


def _checksum(chunk: bytes) -> str:
    """The base64 SHA-256 checksum S3 is given for ``chunk``."""
    return base64.b64encode(hashlib.sha256(chunk).digest()).decode("ascii")


def _planned(
    client: S3ArchiveClient, calls: Sequence[tuple[str, Mapping[str, Any]]]
) -> AbstractContextManager[object]:
    """Tell a client that signs requests ahead which calls are about to be made.

    Each call is ``(method, keyword arguments)``, exactly as it will be made, its body aside. A
    client without ``planned`` signs nothing ahead.
    """
    plan = getattr(client, "planned", None)
    if not calls or plan is None:
        return nullcontext()
    return cast("AbstractContextManager[object]", plan(calls))


def _snapshot_key(owner: str, snapshot_id: str) -> str | None:
    try:
        return snapshot_object_key(owner, snapshot_id)
    except ValueError:
        return None


def lifecycle_object_key(
    *, namespace_sha256: str, sandbox_sha256: str, generation: int, phase: str
) -> str:
    """Return the key of one lifecycle point's archive: a host's sandbox, at one generation."""
    return (
        f"{SANDBOX_ARCHIVE_PREFIX}/v1/{namespace_sha256}/{sandbox_sha256}/"
        f"g{generation}/{phase}.tar.gz"
    )


def _is_precondition_failure(exc: Exception) -> bool:
    return "PreconditionFailed" in _refusal(exc) or 412 in _refusal(exc)


def _is_unknown_upload(exc: Exception) -> bool:
    return "NoSuchUpload" in _refusal(exc)


def is_sandbox_archive_conditional_conflict(exc: Exception) -> bool:
    """Recognize S3's retryable race for an If-None-Match write."""
    return "ConditionalRequestConflict" in _refusal(exc) or 409 in _refusal(exc)


def _refusal(exc: Exception) -> tuple[object, object]:
    """S3's error code and HTTP status, from an exception with boto3's error shape."""
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return None, None
    return (
        response.get("Error", {}).get("Code"),
        response.get("ResponseMetadata", {}).get("HTTPStatusCode"),
    )


def _is_not_found(exc: Exception) -> bool:
    """Recognize an exact-key HEAD whose object does not exist."""
    code, status = _refusal(exc)
    # NoSuchBucket is also a 404, but does not prove that this object alone is absent.
    if code is not None:
        return code in {"404", "NoSuchKey", "NotFound"}
    return status == 404


def _validate_upload_size(size: int, *, maximum: int) -> None:
    if not 0 <= size <= maximum:
        raise SandboxArchiveUploadError(
            f"sandbox archive size must be between 0 and {maximum} bytes"
        )


def _check_deadline(deadline: float | None, clock: Callable[[], float]) -> None:
    if deadline is not None and clock() >= deadline:
        raise SandboxArchiveDeadlineExceeded("sandbox archive operation deadline exceeded")


def _read_exact(body: BinaryIO, size: int, *, check: Callable[[], None] = lambda: None) -> bytes:
    """Read exactly ``size`` bytes, without copying a read that returns them all."""
    pieces: list[bytes] = []
    received = 0
    while received < size:
        check()
        chunk = body.read(size - received)
        if not chunk:
            raise SandboxArchiveUploadError("sandbox archive stream ended before its declared size")
        pieces.append(chunk)
        received += len(chunk)
    check()
    return pieces[0] if len(pieces) == 1 else b"".join(pieces)


def _require_eof(body: BinaryIO) -> None:
    if body.read(1):
        raise SandboxArchiveUploadError("sandbox archive stream exceeds its declared size")


class _PartReader:
    """Read a body's parts by offset, from several threads at once.

    A file is read with ``os.pread``, which leaves its shared position alone. Any other stream is
    read under a lock.
    """

    def __init__(self, body: BinaryIO) -> None:
        self._body = body
        self._lock = threading.Lock()
        self._start = body.tell()
        try:
            # Bytes still in a writer's buffer are not yet in the file.
            body.flush()
            self._fd: int | None = body.fileno()
        except (AttributeError, OSError):
            self._fd = None

    def read(self, offset: int, length: int) -> bytes:
        """Return the ``length`` bytes at ``offset`` past where the body started."""
        if self._fd is None:
            with self._lock:
                self._body.seek(self._start + offset)
                return _read_exact(self._body, length)
        pieces: list[bytes] = []
        while length:
            piece = os.pread(self._fd, length, self._start + offset)
            if not piece:
                raise SandboxArchiveUploadError(
                    "sandbox archive stream ended before its declared size"
                )
            pieces.append(piece)
            offset += len(piece)
            length -= len(piece)
        return pieces[0] if len(pieces) == 1 else b"".join(pieces)

    def require_end(self, size: int) -> None:
        """Refuse a body that has bytes past its declared ``size``."""
        if self._fd is None:
            with self._lock:
                self._body.seek(self._start + size)
                _require_eof(self._body)
        elif os.pread(self._fd, 1, self._start + size):
            raise SandboxArchiveUploadError("sandbox archive stream exceeds its declared size")


def _require_checksum(response: Mapping[str, Any], checksum: str, what: str) -> None:
    if _optional_response_string(response, "ChecksumSHA256") not in (None, checksum):
        raise SandboxArchiveUploadError(f"S3 returned a different SHA-256 checksum{what}")


def _required_response_string(response: Mapping[str, Any], name: str) -> str:
    value = _optional_response_string(response, name)
    if value is None:
        raise SandboxArchiveUploadError(f"S3 response is missing {name}")
    return value


def _required_version_id(response: Mapping[str, Any]) -> str:
    """Require proof that S3 committed a non-null object version."""
    value = _required_response_string(response, "VersionId")
    if value.strip() != value or len(value) > 1024 or value.lower() == "null":
        raise SandboxArchiveUploadError(
            "S3 returned an invalid or null VersionId for a versioned sandbox archive"
        )
    return value


def _optional_response_string(response: Mapping[str, Any], name: str) -> str | None:
    value = response.get(name)
    return value if isinstance(value, str) and value else None
