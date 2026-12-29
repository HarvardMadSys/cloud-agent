"""Sign archive requests for hosts with the control plane's own S3 identity.

A presigned URL lists the headers its signature covers: the conditional, checksum,
length, metadata, encryption and expected bucket owner are among them, so S3 refuses a
request that drops or alters one. They are captured from the SDK's own request just
before it is signed. The body is not signed; the signed checksum and length bind it.

Each request goes to the bucket's regional endpoint, since hosts follow no redirect, and
endpoint overrides from the environment are ignored. Bucket versioning is checked here,
before any write that could replace a stored version in place.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Protocol, cast
from urllib.parse import parse_qs, urlsplit

from botocore.exceptions import BotoCoreError, ClientError

from cloud_agent.domain.errors import Refused
from cloud_agent.sandbox_archive.sandbox_archive import regional_s3_client
from cloud_agent.schemas.archive_requests import ARCHIVE_REQUEST_EXPIRES_S

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.sandbox_archive.archive_requests import SigningRequest
    from cloud_agent.schemas.archive_requests import ArchiveHttpMethod
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

#: How long a confirmed ``Enabled`` versioning answer is reused.
VERSIONING_RECHECK_S: Final = 60.0
#: How long any other answer is reused, so hosts' retries do not each become a request to S3.
VERSIONING_REFUSAL_RECHECK_S: Final = 10.0


class ArchiveStorageUnavailable(RuntimeError):
    """S3 could not be asked, or refused the control plane's own request."""


class ArchiveVersioningDisabled(Refused):
    """The archive bucket does not keep object versions, so no write is signed."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "archive_versioning_disabled",
            "The archive bucket must keep object versions before archives are written.",
        )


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
    return cast("_S3Client", regional_s3_client(policy))


class ArchiveSigner:
    """Presign archive requests, and confirm bucket versioning before writes.

    One SDK client is kept until the policy's region or credentials change.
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

    def sign(self, policy: SandboxArchivePolicy, request: SigningRequest) -> SignedRequest:
        """Presign one request and return it with every header its signature covers."""
        client = self._client_for(policy)
        self._signing.headers = None
        try:
            url = client.generate_presigned_url(
                ClientMethod=request.client_method,
                Params=request.params,
                ExpiresIn=ARCHIVE_REQUEST_EXPIRES_S,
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
            method=request.http_method,
            url=url,
            headers=headers,
            expires_in=ARCHIVE_REQUEST_EXPIRES_S,
        )

    def require_versioning(self, policy: SandboxArchivePolicy) -> None:
        """Refuse unless the policy's bucket keeps object versions.

        Raises:
            ArchiveVersioningDisabled: S3 answered, and versioning is not ``Enabled``.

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
                    raise ArchiveVersioningDisabled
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
            raise ArchiveVersioningDisabled
