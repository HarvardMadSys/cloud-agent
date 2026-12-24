"""Control-plane S3 storage for immutable, verified sandbox deletion archives.

The destination and credentials are the deployment's sandbox archive policy. The host

receives short-lived upload capabilities, each for one checksum-bound part of one object, never an

AWS credential or a caller-selected bucket or key.

An archive is stored with a multipart upload, since a single PUT takes at most 5 GiB. S3 gives a
multipart object no SHA-256 of its whole content, only one over its parts' SHA-256 digests. The
control plane computes that same value from the digests the host took of the parts, and accepts the
object only if S3's equals it: every part, their order and their number are then as the host hashed
them.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import re
from dataclasses import dataclass, field
from typing import Any, Protocol, cast
from urllib.parse import quote, urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.archive_requests import ARCHIVE_REQUEST_EXPIRES_S
from cloud_agent_shared.sandbox_archive_settings import (
    GIB,
    MAX_DELETION_ARCHIVE_BYTES,
    MAX_MULTIPART_PARTS,
    SANDBOX_ARCHIVE_PREFIX,
    SandboxArchivePolicy,
    SandboxArchivePolicyError,
)

logger = get_logger(__name__)
ARCHIVE_CONTENT_TYPE = "application/octet-stream"
_SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z")
#: A SHA-256 digest in base64, as S3 writes it.
_PART_SHA256 = re.compile(r"[A-Za-z0-9+/]{43}=\Z")
_BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]\Z")
#: What S3 answers to a completion whose parts are not those it got, or cannot make one object.
_REFUSED_PARTS_CODES = frozenset(
    {"BadDigest", "EntityTooSmall", "InvalidPart", "InvalidPartOrder", "InvalidRequest"}
)
#: Lifecycle archives use the ``v1/`` and ``v2/`` key spaces beside it.
DELETION_ARCHIVE_PREFIX = f"{SANDBOX_ARCHIVE_PREFIX}/deletion"


class SandboxArchiveError(RuntimeError):
    """An archive could not be prepared or verified; deletion must not proceed."""


class SandboxArchiveUnavailable(SandboxArchiveError):
    """No archive bucket is configured for this deployment."""


class SandboxArchiveMissing(SandboxArchiveError):
    """No object is stored at the key.

    S3 also answers so to a credential that may read the object but not list its bucket.
    """


class SandboxArchiveVerificationError(SandboxArchiveError):
    """What S3 stored is not the expected complete archive; no retry changes that."""


class _ArchivePolicySource(Protocol):
    async def sandbox_archive_policy(self) -> SandboxArchivePolicy: ...


class _S3Client(Protocol):
    def generate_presigned_url(
        self,
        ClientMethod: str,
        Params: dict[str, Any],
        ExpiresIn: int,
        HttpMethod: str,
    ) -> str: ...

    def head_object(self, **kwargs: Any) -> dict[str, Any]: ...

    def create_multipart_upload(self, **kwargs: Any) -> dict[str, Any]: ...

    def complete_multipart_upload(self, **kwargs: Any) -> dict[str, Any]: ...

    def abort_multipart_upload(self, **kwargs: Any) -> dict[str, Any]: ...


@dataclass(frozen=True)
class SandboxArchiveConfiguration:
    """Where deletion archives go; ``bucket`` is empty when the archive policy is disabled."""

    bucket: str = ""
    region: str = ""
    expected_bucket_owner: str = ""
    prefix: str = DELETION_ARCHIVE_PREFIX
    aws_access_key_id: str = field(default="", repr=False)
    aws_secret_access_key: str = field(default="", repr=False)

    @classmethod
    def from_policy(cls, policy: SandboxArchivePolicy) -> SandboxArchiveConfiguration:
        """The deletion destination of an enabled policy; none of a disabled one."""
        if not policy.enabled:
            return cls()
        return cls(
            bucket=policy.bucket,
            region=policy.region,
            expected_bucket_owner=policy.expected_bucket_owner,
            aws_access_key_id=policy.aws_access_key_id,
            aws_secret_access_key=policy.aws_secret_access_key,
        )


def regional_s3_client(source: SandboxArchivePolicy | SandboxArchiveConfiguration) -> Any:
    """The SDK client archives are signed with: the saved key, or the standard chain.

    It signs for the bucket's regional endpoint. S3 answers the SDK's default, the global one,
    with a redirect that hosts do not follow, or refuses it in a region opened since 2019.
    """
    credentials = (
        {
            "aws_access_key_id": source.aws_access_key_id,
            "aws_secret_access_key": source.aws_secret_access_key,
        }
        if source.aws_access_key_id
        else {}
    )
    config = Config(
        signature_version="s3v4",
        s3={"addressing_style": "virtual", "us_east_1_regional_endpoint": "regional"},
        connect_timeout=5,
        read_timeout=30,
        retries={"mode": "standard", "total_max_attempts": 2},
        ignore_configured_endpoint_urls=True,
    )
    return boto3.client("s3", region_name=source.region or None, config=config, **credentials)


@dataclass(frozen=True)
class ArchiveParts:
    """An archive as its host packed it: its SHA-256 and size, and each part's SHA-256."""

    sha256: str
    size_bytes: int
    part_bytes: int
    part_sha256s: tuple[str, ...]

    @classmethod
    def from_receipt(cls, receipt: dict[str, Any]) -> ArchiveParts:
        """Read a host's prepare receipt; refuse parts that do not make up the whole archive."""
        sha256: Any = receipt.get("sha256")
        size_bytes: Any = receipt.get("size_bytes")
        part_bytes, digests = receipt.get("part_bytes"), receipt.get("part_sha256s")
        _archive_checksum(sha256, size_bytes)
        if (
            type(part_bytes) is not int
            or part_bytes <= 0
            or not isinstance(digests, list)
            or len(digests) != -(-size_bytes // part_bytes)
            or len(digests) > MAX_MULTIPART_PARTS
            or not all(isinstance(value, str) and _PART_SHA256.match(value) for value in digests)
        ):
            raise ValueError("The host did not describe the archive's parts")
        return cls(sha256, size_bytes, part_bytes, tuple(digests))

    @property
    def composite_sha256(self) -> str:
        """What S3 answers as the SHA-256 of an object made of exactly these parts."""
        digests = b"".join(base64.b64decode(value) for value in self.part_sha256s)
        composite = base64.b64encode(hashlib.sha256(digests).digest()).decode("ascii")
        return f"{composite}-{len(self.part_sha256s)}"


@dataclass(frozen=True)
class ArchiveReceipt:
    """Verified S3 location, safe to persist as an audit receipt."""

    archive_uri: str
    version_id: str | None = None


def _archive_checksum(sha256: Any, size_bytes: Any) -> str:
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        raise SandboxArchiveError("A complete SHA-256 digest is required for the archive")
    if (
        not isinstance(size_bytes, int)
        or isinstance(size_bytes, bool)
        or size_bytes <= 0
        or size_bytes > MAX_DELETION_ARCHIVE_BYTES
    ):
        raise SandboxArchiveError(
            f"The archive must be between 1 byte and {MAX_DELETION_ARCHIVE_BYTES // GIB} GiB"
        )
    return base64.b64encode(bytes.fromhex(sha256)).decode("ascii")


def _s3_code(exc: BotoCoreError | ClientError) -> str:
    """S3's error code, or what kept the SDK from getting an answer."""
    code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else None
    return code or type(exc).__name__


def _http_status(exc: BotoCoreError | ClientError) -> int | None:
    """The HTTP status S3 answered with, if it answered."""
    if not isinstance(exc, ClientError):
        return None
    return exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")


def _log_s3_failure(action: str, exc: BotoCoreError | ClientError) -> None:
    """Log S3's error code, without its text."""
    logger.warning("Sandbox archive upload was not %s", action, extra={"error": _s3_code(exc)})


def deletion_archive_key(sandbox_id: str, request_id: str, *, prefix: str) -> str:
    """Name the request's object, before the host produces its bytes."""
    segments = (prefix.strip("/"), _identifier(sandbox_id), _identifier(request_id), "archive.tar")
    return "/".join(filter(None, segments))


def _identifier(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value in {".", ".."}
        or len(value.encode("utf-8")) > 256
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise SandboxArchiveError("A valid sandbox and archive request identity are required")
    return quote(value, safe="")


class S3SandboxArchiveStore:
    """Run conditional multipart uploads and verify service-computed SHA-256 checksums."""

    def __init__(
        self,
        configuration: SandboxArchiveConfiguration,
        *,
        client: _S3Client | None = None,
    ) -> None:
        self.configuration = configuration
        self._client = client

    @classmethod
    async def for_deployment(cls, host_pool: _ArchivePolicySource) -> S3SandboxArchiveStore:
        """The stored archive policy's store; one that does not parse or open is unavailable."""
        try:
            policy = await host_pool.sandbox_archive_policy()
        except SandboxArchivePolicyError:
            return cls(SandboxArchiveConfiguration())
        return cls(SandboxArchiveConfiguration.from_policy(policy))

    @property
    def available(self) -> bool:
        """Whether a bucket is configured, independent of remote reachability."""
        return bool(self.configuration.bucket)

    def _require_available(self) -> None:
        if not self.available:
            raise SandboxArchiveUnavailable("Enable sandbox archives before deletion")

    def _get_client(self) -> _S3Client:
        if self._client is None:
            self._client = cast("_S3Client", regional_s3_client(self.configuration))
        return self._client

    def key_for(self, sandbox_id: str, request_id: str) -> str:
        """Name the request object before the host produces its archive bytes."""
        self._require_available()
        key = deletion_archive_key(sandbox_id, request_id, prefix=self.configuration.prefix)
        if len(key.encode("utf-8")) > 1024:
            raise SandboxArchiveError("The configured archive object key exceeds the S3 limit")
        return key

    async def start_upload(self, key: str) -> str:
        """Begin the archive's multipart upload; answer its upload id."""
        self._require_available()

        def create() -> str:
            answer = self._get_client().create_multipart_upload(
                Bucket=self.configuration.bucket,
                Key=key,
                ContentType=ARCHIVE_CONTENT_TYPE,
                # S3 then refuses a part without its SHA-256, and keeps the composite.
                ChecksumAlgorithm="SHA256",
            )
            return str(answer["UploadId"])

        try:
            return await asyncio.to_thread(create)
        except (BotoCoreError, ClientError):
            raise SandboxArchiveError("Unable to begin the sandbox archive upload") from None

    async def sign_parts(
        self, key: str, upload_id: str, archive: ArchiveParts, numbers: list[int]
    ) -> list[dict[str, Any]]:
        """Sign one PUT for each numbered part, bound to its exact length and SHA-256."""

        def sign(number: int) -> dict[str, Any]:
            offset = (number - 1) * archive.part_bytes
            length = min(archive.part_bytes, archive.size_bytes - offset)
            checksum = archive.part_sha256s[number - 1]
            url = self._get_client().generate_presigned_url(
                "upload_part",
                Params={
                    "Bucket": self.configuration.bucket,
                    "Key": key,
                    "UploadId": upload_id,
                    "PartNumber": number,
                    "ContentLength": length,
                    "ChecksumSHA256": checksum,
                },
                ExpiresIn=ARCHIVE_REQUEST_EXPIRES_S,
                HttpMethod="PUT",
            )
            headers = {"Content-Length": str(length), "x-amz-checksum-sha256": checksum}
            return {
                "number": number,
                "url": url,
                "headers": headers,
                "expires_in": ARCHIVE_REQUEST_EXPIRES_S,
            }

        try:
            return await asyncio.to_thread(lambda: [sign(number) for number in numbers])
        except (BotoCoreError, ClientError):
            raise SandboxArchiveError("Unable to sign the sandbox archive upload") from None

    async def complete_upload(
        self, key: str, upload_id: str, archive: ArchiveParts, etags: dict[int, str]
    ) -> None:
        """Have S3 assemble the parts into the object, unless the key already has one.

        A failure is only logged. The object may be there all the same, from an earlier attempt or
        because the answer was lost, and :meth:`verify_archive` decides that.

        Raises:
            SandboxArchiveVerificationError: S3 refused the parts as not those it got.

        """

        def complete() -> None:
            self._get_client().complete_multipart_upload(
                Bucket=self.configuration.bucket,
                Key=key,
                UploadId=upload_id,
                MultipartUpload={
                    "Parts": [
                        {"PartNumber": number, "ETag": etags[number], "ChecksumSHA256": checksum}
                        for number, checksum in enumerate(archive.part_sha256s, start=1)
                    ]
                },
                MpuObjectSize=archive.size_bytes,
                IfNoneMatch="*",
            )

        try:
            await asyncio.to_thread(complete)
        except (BotoCoreError, ClientError) as exc:
            _log_s3_failure("completed", exc)
            await self.abort_upload(key, upload_id)
            if _s3_code(exc) in _REFUSED_PARTS_CODES:
                raise SandboxArchiveVerificationError("S3 refused the archive's parts") from None

    async def abort_upload(self, key: str, upload_id: str) -> None:
        """Have S3 drop an unfinished upload's parts; the bucket's lifecycle rule covers a failure.

        An upload that did complete, or was dropped before, has nothing left to drop. A part that
        was still on its way then may be stored after it, until the upload is dropped again.
        """
        try:
            await asyncio.to_thread(
                lambda: self._get_client().abort_multipart_upload(
                    Bucket=self.configuration.bucket, Key=key, UploadId=upload_id
                )
            )
        except (BotoCoreError, ClientError) as exc:
            if _s3_code(exc) != "NoSuchUpload":
                _log_s3_failure("aborted", exc)

    async def verify_checkpoint(self, key: str, version_id: str, size_bytes: int) -> None:
        """Check that one version of a checkpoint is still stored, with the size it was reported.

        The restoring host checks its content.

        Raises:
            SandboxArchiveMissing: S3 has no such version.
            SandboxArchiveVerificationError: The object has another size.
            SandboxArchiveError: S3 did not answer, or refused to say. For a missing object it
                refuses a credential that may not list the bucket.

        """
        self._require_available()
        request: dict[str, Any] = {
            "Bucket": self.configuration.bucket,
            "Key": key,
            "VersionId": version_id,
        }
        if self.configuration.expected_bucket_owner:
            request["ExpectedBucketOwner"] = self.configuration.expected_bucket_owner
        try:
            stored = await asyncio.to_thread(lambda: self._get_client().head_object(**request))
        except (BotoCoreError, ClientError) as exc:
            if _http_status(exc) == 404:
                raise SandboxArchiveMissing("S3 no longer has the checkpoint") from None
            logger.warning("Sandbox checkpoint was not checked", extra={"error": _s3_code(exc)})
            raise SandboxArchiveError("Unable to check the sandbox checkpoint in S3") from None
        if stored.get("ContentLength") != size_bytes:
            raise SandboxArchiveVerificationError("The S3 checkpoint has another size")

    async def verify_archive(
        self, key: str, sha256: str, size_bytes: int, composite_sha256: str | None = None
    ) -> ArchiveReceipt:
        """Verify a current object key or an already trusted, persisted S3 receipt URI.

        S3's own checksum of the object must be ``composite_sha256`` for an archive stored in parts
        (:attr:`ArchiveParts.composite_sha256`), and ``sha256`` for one stored with a single PUT.

        A persisted URI keeps its original bucket and prefix. Callers must obtain it from the
        control-plane deletion record, never from a browser or host-selected location.

        Raises:
            SandboxArchiveMissing: S3 has no object there.
            SandboxArchiveVerificationError: The object is not that archive.
            SandboxArchiveError: S3 did not answer, or not with the object's state.

        """
        whole = _archive_checksum(sha256, size_bytes)
        checksum, checksum_type = (
            (composite_sha256, "COMPOSITE") if composite_sha256 else (whole, "FULL_OBJECT")
        )
        bucket = self.configuration.bucket
        persisted_uri = key.startswith("s3://")
        if persisted_uri:
            parsed = urlsplit(key)
            if (
                not _BUCKET.fullmatch(parsed.netloc)
                or parsed.query
                or parsed.fragment
                or not parsed.path.startswith("/")
            ):
                raise SandboxArchiveVerificationError("The persisted S3 archive URI is invalid")
            bucket = parsed.netloc
            key = parsed.path[1:]
        else:
            self._require_available()
        prefix = self.configuration.prefix.strip("/")
        relative = key if persisted_uri else (key.removeprefix(f"{prefix}/") if prefix else key)
        segments = relative.split("/")
        if (
            (not persisted_uri and prefix and not key.startswith(f"{prefix}/"))
            or (len(segments) < 3 if persisted_uri else len(segments) != 3)
            or not all(segments)
            or any(segment in {".", ".."} for segment in segments[:-1])
            or any(ord(char) < 32 or ord(char) == 127 for char in key)
            or segments[-1] != "archive.tar"
            or len(key.encode("utf-8")) > 1024
        ):
            raise SandboxArchiveVerificationError("The archive object is outside the request scope")

        request: dict[str, Any] = {"Bucket": bucket, "Key": key, "ChecksumMode": "ENABLED"}
        owner = self.configuration.expected_bucket_owner
        if owner and bucket == self.configuration.bucket:
            # A receipt in a previous bucket is read without the owner assertion.
            request["ExpectedBucketOwner"] = owner

        def inspect() -> dict[str, Any]:
            return self._get_client().head_object(**request)

        try:
            remote = await asyncio.to_thread(inspect)
        except (BotoCoreError, ClientError) as exc:
            if _http_status(exc) in {403, 404}:
                raise SandboxArchiveMissing("S3 has no object at the archive's key") from None
            raise SandboxArchiveError("Unable to verify the sandbox archive in S3") from None
        actual_checksum = remote.get("ChecksumSHA256")
        actual_size = remote.get("ContentLength")
        if (
            not isinstance(actual_checksum, str)
            or not hmac.compare_digest(actual_checksum, checksum)
            or not isinstance(actual_size, int)
            or isinstance(actual_size, bool)
            or actual_size != size_bytes
            or remote.get("ChecksumType") not in {None, checksum_type}
        ):
            raise SandboxArchiveVerificationError("The S3 archive checksum or size does not match")
        version = remote.get("VersionId")
        return ArchiveReceipt(
            archive_uri=f"s3://{bucket}/{key}",
            version_id=version if isinstance(version, str) else None,
        )
