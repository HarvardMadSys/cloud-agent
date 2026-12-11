"""Sign archive requests for hosts with the control plane's own S3 identity.

The control plane is the only holder of S3 access to archives: the policy's
saved access key when it has one, and otherwise the control plane's standard
AWS SDK chain, such as a workload role. A host receives one presigned request
per operation (:mod:`cloud_agent.sandbox_archive.archive_requests` decides
which), valid for :data:`ARCHIVE_REQUEST_EXPIRES_S` at most.

**What is signed.** A presigned URL carries its signature in the query string
and lists the headers the signature covers. Every header the SDK would send
for the call (the conditional, the checksum, the length, the metadata, the
encryption and the expected bucket owner) is among them, so the host must
send each one unchanged and S3 refuses a request that drops or alters one.
They are captured from the SDK's own request just before it is signed and
returned with the URL. The body is not signed; the signed checksum and length
are what bind a write's bytes.

**Where the URL points.** Each request goes to the bucket's regional endpoint,
virtual-hosted where the bucket name allows it, so it needs no redirect: hosts
follow none. Endpoint overrides inherited from the environment are ignored, as
an unrelated setting must not send archives elsewhere.

**Bucket versioning** is checked here, before any write that could replace a
stored version in place, rather than by every host before every write: hosts
have no permission to ask. A confirmed answer is reused for a minute.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Protocol, cast
from urllib.parse import parse_qs, urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from cloud_agent.schemas.archive_requests import ARCHIVE_REQUEST_EXPIRES_S

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.sandbox_archive.archive_requests import SigningRequest
    from cloud_agent.schemas.archive_requests import ArchiveHttpMethod
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

#: How long a confirmed ``Enabled`` versioning answer is reused.
VERSIONING_RECHECK_S: Final = 60.0
#: How long any other answer is reused before S3 is asked again. Hosts retry
#: failed archives on their own schedule; this keeps a bucket without
#: versioning from turning every retry into a request to S3.
VERSIONING_REFUSAL_RECHECK_S: Final = 10.0


class ArchiveStorageUnavailable(RuntimeError):
    """S3 could not be asked, or refused the control plane's own request."""


class ArchiveVersioningDisabled(RuntimeError):
    """The archive bucket does not keep object versions, so no write is signed."""


class _S3Client(Protocol):
    meta: Any

    def generate_presigned_url(
        self, ClientMethod: str, Params: dict[str, Any], ExpiresIn: int, HttpMethod: str
    ) -> str: ...

    def get_bucket_versioning(self, **kwargs: Any) -> dict[str, Any]: ...


@dataclass(frozen=True)
class SignedRequest:
    """One presigned request and the headers it must be sent with."""

    method: ArchiveHttpMethod
    url: str
    headers: dict[str, str]
    expires_in: int


def default_s3_client(policy: SandboxArchivePolicy) -> _S3Client:
    """The SDK client a policy signs with: its saved key, or the standard chain."""
    credentials = (
        {
            "aws_access_key_id": policy.aws_access_key_id,
            "aws_secret_access_key": policy.aws_secret_access_key,
        }
        if policy.aws_access_key_id
        else {}
    )
    config = Config(
        signature_version="s3v4",
        # The regional endpoint, and the bucket in the host name where its
        # name allows (a dotted name falls back to the path): no redirect.
        s3={"addressing_style": "virtual", "us_east_1_regional_endpoint": "regional"},
        connect_timeout=5,
        read_timeout=30,
        retries={"mode": "standard", "total_max_attempts": 2},
        ignore_configured_endpoint_urls=True,
    )
    return cast(
        "_S3Client",
        boto3.client("s3", region_name=policy.region, config=config, **credentials),
    )


class ArchiveSigner:
    """Presign archive requests, and confirm bucket versioning before writes.

    One SDK client is kept for the policy's region and credentials and made
    again when they change. Signing needs no network once credentials are
    resolved; the versioning check is the only request this sends itself.
    """

    def __init__(
        self,
        *,
        client_factory: Callable[[SandboxArchivePolicy], _S3Client] = default_s3_client,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client_factory = client_factory
        self._clock = clock
        self._lock = threading.Lock()
        self._client: _S3Client | None = None
        self._client_identity: tuple[str, str, str] | None = None
        self._versioning: dict[tuple[str, ...], tuple[bool, float]] = {}
        self._signing = threading.local()

    def _client_for(self, policy: SandboxArchivePolicy) -> _S3Client:
        identity = (policy.region, policy.aws_access_key_id, policy.aws_secret_access_key)
        with self._lock:
            if self._client is None or self._client_identity != identity:
                client = self._client_factory(policy)
                client.meta.events.register("before-sign.s3", self._capture_headers)
                self._client, self._client_identity = client, identity
            return self._client

    def _capture_headers(self, request: Any, **_kwargs: Any) -> None:
        """Keep the headers of the request the SDK is about to sign, on this thread."""
        self._signing.headers = {
            str(name).lower(): value.decode("ascii") if isinstance(value, bytes) else str(value)
            for name, value in request.headers.items()
        }

    def sign(
        self,
        policy: SandboxArchivePolicy,
        request: SigningRequest,
        *,
        expires_in: int = ARCHIVE_REQUEST_EXPIRES_S,
    ) -> SignedRequest:
        """Presign one request and return it with every header its signature covers."""
        client = self._client_for(policy)
        self._signing.headers = None
        try:
            url = client.generate_presigned_url(
                ClientMethod=request.client_method,
                Params=request.params,
                ExpiresIn=expires_in,
                HttpMethod=request.http_method,
            )
            captured: dict[str, str] | None = self._signing.headers
        except (BotoCoreError, ClientError) as exc:
            raise ArchiveStorageUnavailable(
                f"the archive request could not be signed ({type(exc).__name__})"
            ) from None
        finally:
            self._signing.headers = None
        if captured is None:
            raise ArchiveStorageUnavailable("the SDK signed no request")
        signed_names = parse_qs(urlsplit(url).query).get("X-Amz-SignedHeaders", [""])[0]
        headers: dict[str, str] = {}
        for name in signed_names.split(";"):
            if name == "host":
                continue
            if name not in captured:
                raise ArchiveStorageUnavailable(f"the signed header {name} has no value")
            headers[name] = captured[name]
        return SignedRequest(
            method=request.http_method, url=url, headers=headers, expires_in=expires_in
        )

    def require_versioning(self, policy: SandboxArchivePolicy) -> None:
        """Refuse unless the policy's bucket keeps object versions.

        Raises:
            ArchiveVersioningDisabled: S3 answered, and versioning is not
                ``Enabled``.
            ArchiveStorageUnavailable: S3 could not be asked.
        """
        identity = (
            policy.bucket,
            policy.region,
            policy.expected_bucket_owner,
            policy.aws_access_key_id,
        )
        with self._lock:
            known = self._versioning.get(identity)
        if known is not None:
            enabled, checked_at = known
            reuse = VERSIONING_RECHECK_S if enabled else VERSIONING_REFUSAL_RECHECK_S
            if self._clock() - checked_at < reuse:
                if not enabled:
                    raise ArchiveVersioningDisabled("archive bucket versioning is not enabled")
                return
        owner = (
            {"ExpectedBucketOwner": policy.expected_bucket_owner}
            if policy.expected_bucket_owner
            else {}
        )
        try:
            answer = self._client_for(policy).get_bucket_versioning(Bucket=policy.bucket, **owner)
        except (BotoCoreError, ClientError) as exc:
            raise ArchiveStorageUnavailable(
                f"archive bucket versioning could not be read ({type(exc).__name__})"
            ) from None
        enabled = answer.get("Status") == "Enabled"
        with self._lock:
            # Only the current policy's answer is worth keeping.
            self._versioning = {identity: (enabled, self._clock())}
        if not enabled:
            raise ArchiveVersioningDisabled("archive bucket versioning is not enabled")


__all__ = [
    "VERSIONING_RECHECK_S",
    "VERSIONING_REFUSAL_RECHECK_S",
    "ArchiveSigner",
    "ArchiveStorageUnavailable",
    "ArchiveVersioningDisabled",
    "SignedRequest",
    "default_s3_client",
]
