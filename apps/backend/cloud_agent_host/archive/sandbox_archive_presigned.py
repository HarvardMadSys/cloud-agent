"""S3 archive requests the control plane signs, sent to S3 from the sandbox manager.

The sandbox manager holds no S3 credential. For each call the uploader
(:mod:`cloud_agent_host.archive.sandbox_archive_s3`) makes, this client asks the control plane,
through this host's archive relay (:mod:`cloud_agent_host.archive_relay`), for one presigned
request: that exact operation on one object. The request goes to S3 from here with exactly the
headers the signature covers.

It is called as boto3's S3 client is, and raises S3's own refusals in boto3's error shape. A refusal
or outage on the way to the control plane is an :class:`ArchiveSigningError`, which has no such
shape: it must never read as a conflict that trying again settles.

Calls named ahead with :meth:`PresignedS3ArchiveClient.planned` are signed together when the first
of them is made: up to :data:`SIGNING_WINDOW` of one object's calls in one request, so a refusal for
one object never fails another's.

Redirects are not followed: each URL is signed for one endpoint.
"""

from __future__ import annotations

import copy
import json
import threading
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final, Protocol
from urllib.parse import urlsplit

import httpx

from cloud_agent_host.archive.sandbox_archive_s3 import (
    S3_CONNECT_TIMEOUT_S,
    S3_READ_TIMEOUT_S,
    S3_TOTAL_MAX_ATTEMPTS,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

#: A service on the host stack's private network, which no sandbox reaches.
ARCHIVE_RELAY_PORT: Final = 8093
ARCHIVE_RELAY_PATH: Final = "/archive-requests"
ARCHIVE_RELAY_URL: Final = f"http://archive-relay:{ARCHIVE_RELAY_PORT}{ARCHIVE_RELAY_PATH}"
#: The header the sandbox manager's own routes read its token from.
MANAGER_TOKEN_HEADER: Final = "X-Agent-Workspace-Token"

#: **Mirrors** of ``MAX_ARCHIVE_OPERATIONS`` and ``ARCHIVE_REQUEST_EXPIRES_S`` in
#: ``cloud_agent.schemas.archive_requests``: this package runs on hosts, which have no control-plane
#: code. ``test_sandbox_archive_presigned.py`` checks that the two agree.
MAX_SIGNED_OPERATIONS: Final = 128
MAX_SIGNED_EXPIRES_S: Final = 300
#: The most of one object's calls signed in one request.
SIGNING_WINDOW: Final = 32
#: A request signed ahead is sent only while at least this much of it remains.
FRESH_MARGIN_S: Final = 60.0

#: 128 signed requests, with room.
_ANSWER_MAX_BYTES: Final = 4 * 1024 * 1024
#: S3's results and errors are a few hundred bytes.
_S3_XML_MAX_BYTES: Final = 64 * 1024
#: The control plane may ask S3 about the bucket's versioning before it signs.
_SIGNING_TIMEOUT: Final = httpx.Timeout(65.0, connect=5.0)
_S3_TIMEOUT: Final = httpx.Timeout(float(S3_READ_TIMEOUT_S), connect=float(S3_CONNECT_TIMEOUT_S))
#: Requests in flight to S3 at once: several uploads' parts and a restore's ranges.
_S3_CONNECTIONS: Final = 32
#: How long a call waits for a window another call is having signed, before it asks for its own: two
#: signing attempts.
_WINDOW_WAIT_S: Final = 135.0
#: A body is sent in pieces of this size when its upload may be stopped.
_BODY_PIECE_BYTES: Final = 256 * 1024
_RETRY_STATUSES: Final = frozenset({500, 502, 503, 504})
_RETRY_CODES: Final = frozenset(
    {"InternalError", "RequestTimeout", "ServiceUnavailable", "SlowDown"}
)
#: The control plane's refusals that name no fault of the request.
_PASSING_REFUSALS: Final = frozenset({HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS})
_PASSING_S3_CODES: Final = frozenset({"ConditionalRequestConflict", "NoSuchUpload"})
_S3_NAMESPACE: Final = "http://s3.amazonaws.com/doc/2006-03-01/"

#: The HTTP method each call is signed for.
_METHODS: Final[dict[str, str]] = {
    "head_object": "HEAD",
    "get_object": "GET",
    "put_object": "PUT",
    "create_multipart_upload": "POST",
    "upload_part": "PUT",
    "complete_multipart_upload": "POST",
    "abort_multipart_upload": "DELETE",
    "delete_object": "DELETE",
}
#: Each call's parameters, and the operation field each becomes.
_FIELDS: Final[dict[str, dict[str, str]]] = {
    "head_object": {"Key": "key"},
    "get_object": {
        "Key": "key",
        "VersionId": "version_id",
        "Range": "range",
        "IfMatch": "if_match",
    },
    "put_object": {
        "Key": "key",
        "ContentLength": "content_length",
        "ContentType": "content_type",
        "Metadata": "metadata",
        "ChecksumSHA256": "checksum_sha256",
        "IfNoneMatch": "if_none_match",
    },
    "create_multipart_upload": {
        "Key": "key",
        "ContentType": "content_type",
        "Metadata": "metadata",
    },
    "upload_part": {
        "Key": "key",
        "UploadId": "upload_id",
        "PartNumber": "part_number",
        "ContentLength": "content_length",
        "ChecksumSHA256": "checksum_sha256",
    },
    "complete_multipart_upload": {
        "Key": "key",
        "UploadId": "upload_id",
        "IfNoneMatch": "if_none_match",
    },
    "abort_multipart_upload": {"Key": "key", "UploadId": "upload_id"},
    "delete_object": {"Key": "key", "VersionId": "version_id"},
}
#: Parameters the control plane sets from its own policy; they are not sent.
_POLICY_PARAMETERS: Final = frozenset(
    {"Bucket", "ExpectedBucketOwner", "ServerSideEncryption", "SSEKMSKeyId", "ChecksumAlgorithm"}
)
#: What a call carries that is not signed.
_UNSIGNED: Final[dict[str, frozenset[str]]] = {
    "put_object": frozenset({"Body"}),
    "upload_part": frozenset({"Body"}),
    "complete_multipart_upload": frozenset({"MultipartUpload"}),
}
#: The answer's headers each call returns, under boto3's names.
_ANSWER_HEADERS: Final = (
    ("etag", "ETag"),
    ("content-type", "ContentType"),
    ("content-range", "ContentRange"),
    ("x-amz-version-id", "VersionId"),
    ("x-amz-server-side-encryption", "ServerSideEncryption"),
    ("x-amz-server-side-encryption-aws-kms-key-id", "SSEKMSKeyId"),
    ("x-amz-checksum-sha256", "ChecksumSHA256"),
)


class ArchiveSigningError(RuntimeError):
    """The control plane did not sign an archive request, or could not be asked.

    ``status`` is the answer's HTTP status when one came, and ``error_type`` the name it gave the
    refusal.
    """

    def __init__(
        self, message: str, *, status: int | None = None, error_type: str | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.error_type = error_type


class S3ArchiveError(RuntimeError):
    """S3 refused an archive request; ``response`` has boto3's error shape."""

    def __init__(self, action: str, status: int, code: str, message: str) -> None:
        super().__init__(f"S3 refused {action}: {status} {code}")
        self.status = status
        self.code = code
        self.response: dict[str, Any] = {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status},
        }

    @property
    def retryable(self) -> bool:
        """Whether S3 said the request may succeed if sent again."""
        return self.status in _RETRY_STATUSES or self.code in _RETRY_CODES


class S3ArchiveUnreachable(RuntimeError):
    """An archive request did not reach S3, or its answer broke off.

    It names no URL: a signed URL in a log could be used until it expires.
    """


def archive_fault_passes(error: Exception) -> bool:
    """Whether a new upload may well succeed soon after one that failed with ``error``.

    The control plane or S3 did not answer, or said that it could not just then; or S3 no longer has
    the multipart upload, which a new one replaces, or still ends an earlier write of the same
    object. Any other refusal is not such a fault.
    """
    if isinstance(error, ArchiveSigningError):
        return (
            error.status is None
            or error.status >= HTTPStatus.INTERNAL_SERVER_ERROR
            or error.status in _PASSING_REFUSALS
        )
    if isinstance(error, S3ArchiveError):
        return error.retryable or error.code in _PASSING_S3_CODES
    return isinstance(error, S3ArchiveUnreachable)


@dataclass(frozen=True)
class SignedArchiveRequest:
    """One presigned request, sent with exactly these headers."""

    method: str
    url: str
    headers: Mapping[str, str]
    expires_in: int


class ArchiveRequestSigner(Protocol):
    """Has archive operations signed."""

    def sign(
        self, bucket: str, operations: Sequence[Mapping[str, Any]]
    ) -> list[SignedArchiveRequest]:
        """Return one signed request for each operation, in the same order."""

    def close(self) -> None:
        """Release the connections the signer keeps."""


class RelayArchiveSigner:
    """Ask the control plane, through this host's archive relay, to sign archive requests."""

    def __init__(
        self, *, token: str, url: str = ARCHIVE_RELAY_URL, client: httpx.Client | None = None
    ) -> None:
        """Reach the relay at ``url``; a ``client`` given is the caller's to close."""
        if not token:
            raise ValueError("the archive relay takes the sandbox manager's token")
        self._url = url
        self._token = token
        self._owns_http = client is None
        self._http = client or httpx.Client(timeout=_SIGNING_TIMEOUT, follow_redirects=False)

    def close(self) -> None:
        """Close the connection pool to the relay, unless the caller gave it."""
        if self._owns_http:
            self._http.close()

    def sign(
        self, bucket: str, operations: Sequence[Mapping[str, Any]]
    ) -> list[SignedArchiveRequest]:
        """Return one signed request for each operation, or raise ``ArchiveSigningError``."""
        status, body = self._post({"bucket": bucket, "operations": list(operations)})
        if status != HTTPStatus.OK:
            raise _signing_refusal(status, body)
        return _signed_requests(body, len(operations))

    def _post(self, payload: dict[str, Any]) -> tuple[int, bytes]:
        for attempt in range(1, 3):
            try:
                with self._http.stream(
                    "POST", self._url, json=payload, headers={MANAGER_TOKEN_HEADER: self._token}
                ) as response:
                    body = _read_bounded(response, _ANSWER_MAX_BYTES)
                    if body is None:
                        raise ArchiveSigningError("the archive relay's answer is too large")
                    return response.status_code, body
            except (httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                # A pooled connection the relay closed, or a relay restarting.
                if attempt == 2:
                    raise ArchiveSigningError(
                        f"the archive relay could not be reached ({type(exc).__name__})"
                    ) from None
            except httpx.HTTPError as exc:
                raise ArchiveSigningError(
                    f"the archive relay did not answer ({type(exc).__name__})"
                ) from None
        raise AssertionError("unreachable archive relay retry state")


@dataclass(frozen=True)
class _Operation:
    """One call, as the control plane is asked to sign it."""

    bucket: str
    key: str
    action: str
    fields: dict[str, Any]
    #: The operation's canonical form, which a call made later must match.
    identity: str


class PresignedS3ArchiveClient:
    """The uploader's S3 client: each request signed by the control plane, then sent from here."""

    def __init__(
        self,
        signer: ArchiveRequestSigner,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        stopped: Callable[[], bool] | None = None,
    ) -> None:
        """Send S3 requests over ``transport``, and give up a body once ``stopped`` says so."""
        self._signer = signer
        self._stopped = stopped
        self._clock = clock
        self._http = httpx.Client(
            transport=transport,
            timeout=_S3_TIMEOUT,
            follow_redirects=False,
            limits=httpx.Limits(
                max_connections=_S3_CONNECTIONS, max_keepalive_connections=_S3_CONNECTIONS
            ),
        )
        self._lock = threading.Lock()
        #: Calls named ahead and not yet signed, by object, in the order named.
        self._planned: dict[tuple[str, str], OrderedDict[str, _Operation]] = {}
        #: Requests signed ahead and not yet sent, with when each was signed.
        self._signed: dict[str, tuple[SignedArchiveRequest, float]] = {}
        #: Calls whose window another call is having signed.
        self._signing: dict[str, threading.Event] = {}

    def until(self, stopped: Callable[[], bool]) -> PresignedS3ArchiveClient:
        """This client, over the same connections, for uploads that end once ``stopped`` says so."""
        client = copy.copy(self)
        client._stopped = stopped
        # Calls are signed ahead only within one upload.
        client._lock = threading.Lock()
        client._planned, client._signed, client._signing = {}, {}, {}
        return client

    def close(self) -> None:
        """Close the connections to S3 and to the relay."""
        try:
            self._http.close()
        finally:
            self._signer.close()

    def head_object(self, **kwargs: Any) -> dict[str, Any]:
        """Read one object's metadata."""
        return self._call("head_object", kwargs)

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        """Read one object, or a range of it; ``Body`` streams it."""
        return self._call("get_object", kwargs)

    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        """Write one object in a single request."""
        return self._call("put_object", kwargs)

    def create_multipart_upload(self, **kwargs: Any) -> dict[str, Any]:
        """Begin a multipart upload."""
        return self._call("create_multipart_upload", kwargs)

    def upload_part(self, **kwargs: Any) -> dict[str, Any]:
        """Send one part of a multipart upload."""
        return self._call("upload_part", kwargs)

    def complete_multipart_upload(self, **kwargs: Any) -> dict[str, Any]:
        """Assemble a multipart upload's parts into its object."""
        return self._call("complete_multipart_upload", kwargs)

    def abort_multipart_upload(self, **kwargs: Any) -> dict[str, Any]:
        """Abandon a multipart upload."""
        return self._call("abort_multipart_upload", kwargs)

    def delete_object(self, **kwargs: Any) -> dict[str, Any]:
        """Delete one object version."""
        return self._call("delete_object", kwargs)

    @contextmanager
    def planned(self, calls: Iterable[tuple[str, Mapping[str, Any]]]) -> Iterator[None]:
        """Name calls about to be made, so each object's are signed a window at a time.

        Each is ``(method, keyword arguments)``, as it will be called, a body aside. What the block
        leaves unmade is forgotten when it ends.
        """
        operations = [_operation(action, call) for action, call in calls]
        with self._lock:
            for operation in operations:
                plan = self._planned.setdefault((operation.bucket, operation.key), OrderedDict())
                plan[operation.identity] = operation
        try:
            yield
        finally:
            with self._lock:
                for operation in operations:
                    self._signed.pop(operation.identity, None)
                    left = self._planned.get((operation.bucket, operation.key))
                    if left is not None:
                        left.pop(operation.identity, None)
                        if not left:
                            del self._planned[(operation.bucket, operation.key)]

    def _call(self, action: str, call: Mapping[str, Any]) -> dict[str, Any]:
        operation = _operation(action, call)
        body = _body(action, call)
        signed, signed_at = self._request_for(operation)
        for attempt in range(1, S3_TOTAL_MAX_ATTEMPTS + 1):
            if not self._fresh(signed, signed_at):
                signed, signed_at = self._sign_window(operation, [operation], None)
            try:
                response = self._send(signed, body)
            except httpx.TransportError as exc:
                if attempt < S3_TOTAL_MAX_ATTEMPTS:
                    continue
                raise S3ArchiveUnreachable(
                    f"{action} did not reach S3 ({type(exc).__name__})"
                ) from None
            try:
                return _answer(action, response)
            except S3ArchiveError as exc:
                if not exc.retryable or attempt == S3_TOTAL_MAX_ATTEMPTS:
                    raise
        raise AssertionError("unreachable S3 retry state")

    def _fresh(self, signed: SignedArchiveRequest, signed_at: float) -> bool:
        return self._clock() - signed_at < signed.expires_in - FRESH_MARGIN_S

    def _request_for(self, operation: _Operation) -> tuple[SignedArchiveRequest, float]:
        while True:
            with self._lock:
                ready = self._signed.pop(operation.identity, None)
                if ready is not None and self._fresh(*ready):
                    return ready
                waiting = self._signing.get(operation.identity)
                if waiting is None:
                    window = self._window_locked(operation)
                    done = threading.Event()
                    for member in window:
                        self._signing[member.identity] = done
            if waiting is None:
                return self._sign_window(operation, window, done)
            waiting.wait(_WINDOW_WAIT_S)

    def _window_locked(self, operation: _Operation) -> list[_Operation]:
        """The call, and the next of its object's named calls, up to a window."""
        window = [operation]
        plan = self._planned.get((operation.bucket, operation.key))
        if plan is None or plan.pop(operation.identity, None) is None:
            return window
        while plan and len(window) < SIGNING_WINDOW:
            _identity, following = plan.popitem(last=False)
            if following.identity not in self._signing:
                window.append(following)
        if not plan:
            del self._planned[(operation.bucket, operation.key)]
        return window

    def _sign_window(
        self, operation: _Operation, window: list[_Operation], done: threading.Event | None
    ) -> tuple[SignedArchiveRequest, float]:
        """Have ``window`` signed; keep the others' requests and return the call's own."""
        try:
            requests = self._signer.sign(operation.bucket, [member.fields for member in window])
            for member, request in zip(window, requests, strict=True):
                self._check(member, request)
            signed_at = self._clock()
            with self._lock:
                for member, request in zip(window[1:], requests[1:], strict=True):
                    self._signed[member.identity] = (request, signed_at)
                self._signed = {
                    identity: kept for identity, kept in self._signed.items() if self._fresh(*kept)
                }
            return requests[0], signed_at
        finally:
            if done is not None:
                with self._lock:
                    for member in window:
                        if self._signing.get(member.identity) is done:
                            del self._signing[member.identity]
                done.set()

    def _check(self, operation: _Operation, request: SignedArchiveRequest) -> None:
        if request.method != _METHODS[operation.action] or urlsplit(request.url).scheme != "https":
            raise ArchiveSigningError(
                f"the control plane signed another request than {operation.action}"
            )

    def _send(self, signed: SignedArchiveRequest, body: bytes | None) -> httpx.Response:
        headers = dict(signed.headers)
        # S3 compresses nothing; the stored bytes are what is read.
        headers.setdefault("accept-encoding", "identity")
        content = body if body is None or self._stopped is None else self._pieces(body)
        request = self._http.build_request(
            signed.method, signed.url, headers=headers, content=content
        )
        return self._http.send(request, stream=True)

    def _pieces(self, body: bytes) -> Iterator[bytes]:
        for start in range(0, len(body), _BODY_PIECE_BYTES):
            if self._stopped is not None and self._stopped():
                raise httpx.WriteError("the upload was stopped")
            yield body[start : start + _BODY_PIECE_BYTES]


class _StreamingBody:
    """A GET's body, read as boto3's ``StreamingBody`` is."""

    def __init__(self, response: httpx.Response) -> None:
        self._response = response
        # Decoded, should anything on the way have compressed it: the object's digest is checked
        # either way.
        self._chunks = response.iter_bytes()
        self._pending = b""

    def read(self, amount: int | None = None) -> bytes:
        """Return up to ``amount`` bytes, all that are left without one, ``b""`` at the end."""
        pieces: list[bytes] = []
        held = 0
        while amount is None or amount < 0 or held < amount:
            if not self._pending:
                try:
                    self._pending = next(self._chunks)
                except StopIteration:
                    break
                except httpx.HTTPError as exc:
                    raise S3ArchiveUnreachable(
                        f"the S3 object's stream broke off ({type(exc).__name__})"
                    ) from None
                continue
            take = self._pending if amount is None or amount < 0 else self._pending[: amount - held]
            self._pending = self._pending[len(take) :]
            pieces.append(take)
            held += len(take)
        return b"".join(pieces)

    def close(self) -> None:
        """Release the connection."""
        self._response.close()


def _operation(action: str, call: Mapping[str, Any]) -> _Operation:
    """The operation one call asks the control plane to sign.

    Raises ``TypeError`` for a parameter or value a signed request cannot carry.
    """
    fields = _FIELDS[action]
    unknown = set(call) - set(fields) - _POLICY_PARAMETERS - _UNSIGNED.get(action, frozenset())
    if unknown:
        raise TypeError(f"{action} cannot carry {sorted(unknown)} in a signed archive request")
    if call.get("ChecksumAlgorithm", "SHA256") != "SHA256":
        raise TypeError("archive requests carry SHA-256 checksums")
    operation: dict[str, Any] = {"action": action}
    for name, field in fields.items():
        value: Any = call.get(name)
        if value is None:
            continue
        if name == "IfNoneMatch":
            if value != "*":
                raise TypeError("a signed archive write is conditional only on If-None-Match: *")
            value = True
        elif name == "Metadata":
            value = dict(value)
        operation[field] = value
    bucket, key = call["Bucket"], call["Key"]
    identity = json.dumps([bucket, operation], sort_keys=True, separators=(",", ":"))
    return _Operation(bucket=bucket, key=key, action=action, fields=operation, identity=identity)


def _body(action: str, call: Mapping[str, Any]) -> bytes | None:
    if action == "complete_multipart_upload":
        return _completion(call["MultipartUpload"]["Parts"])
    if action not in ("put_object", "upload_part"):
        return None
    body = call.get("Body")
    if not isinstance(body, bytes):
        raise TypeError(f"{action} sends its body as bytes")
    if len(body) != call.get("ContentLength"):
        raise ValueError(f"{action}'s body is not the length its request is signed for")
    return body


def _completion(parts: Iterable[Mapping[str, Any]]) -> bytes:
    root = ET.Element("CompleteMultipartUpload", xmlns=_S3_NAMESPACE)
    for part in parts:
        element = ET.SubElement(root, "Part")
        for name in ("PartNumber", "ETag", "ChecksumSHA256"):
            if part.get(name) is not None:
                ET.SubElement(element, name).text = str(part[name])
    return ET.tostring(root, encoding="utf-8")


def _answer(action: str, response: httpx.Response) -> dict[str, Any]:
    """Boto3's answer for a call S3 answered, or its error.

    A GET's answer keeps the response open for its body; every other closes it.
    """
    status = response.status_code
    if action == "get_object" and status in (HTTPStatus.OK, HTTPStatus.PARTIAL_CONTENT):
        return {**_answer_headers(response, of_object=True), "Body": _StreamingBody(response)}
    try:
        payload = b"" if action == "head_object" else _read_bounded(response, _S3_XML_MAX_BYTES)
    except httpx.HTTPError as exc:
        raise S3ArchiveUnreachable(
            f"S3's answer to {action} broke off ({type(exc).__name__})"
        ) from None
    finally:
        response.close()
    if payload is None:
        raise S3ArchiveError(action, status, str(status), "the answer is larger than any S3 sends")
    if status >= HTTPStatus.MULTIPLE_CHOICES:
        raise _s3_error(action, status, payload)
    answer = _answer_headers(response, of_object=action == "head_object")
    if action in ("create_multipart_upload", "complete_multipart_upload"):
        answer.update(_result(action, payload))
    return answer


def _answer_headers(response: httpx.Response, *, of_object: bool) -> dict[str, Any]:
    """The answer's headers under boto3's names; an object's metadata and length too."""
    headers = response.headers
    answer: dict[str, Any] = {
        name: headers[header] for header, name in _ANSWER_HEADERS if header in headers
    }
    if of_object:
        answer["Metadata"] = {
            name.removeprefix("x-amz-meta-"): value
            for name, value in headers.items()
            if name.startswith("x-amz-meta-")
        }
        length = headers.get("content-length", "")
        if length.isdigit():
            answer["ContentLength"] = int(length)
    answer["ResponseMetadata"] = {"HTTPStatusCode": response.status_code}
    return answer


def _result(action: str, payload: bytes) -> dict[str, Any]:
    """The fields of a multipart result.

    S3 may answer a completion with an error in a 200, or break off its answer: like boto3, either
    reads as a server error, worth one more try.
    """
    root = _xml(payload)
    if root is None or _local(root.tag) == "Error":
        code = _child_text(root, "Code") if root is not None else None
        message = _child_text(root, "Message") if root is not None else None
        raise S3ArchiveError(action, 500, code or "InternalError", message or "")
    names = ("UploadId",) if action == "create_multipart_upload" else ("ETag", "ChecksumSHA256")
    return {name: value for name in names if (value := _child_text(root, name)) is not None}


def _s3_error(action: str, status: int, payload: bytes) -> S3ArchiveError:
    """S3's refusal; a HEAD's carries no body, and boto3 names it by its status."""
    root = _xml(payload)
    code = _child_text(root, "Code") if root is not None else None
    message = _child_text(root, "Message") if root is not None else None
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        phrase = ""
    return S3ArchiveError(action, status, code or str(status), (message or phrase)[:300])


def _xml(payload: bytes) -> ET.Element | None:
    if not payload.strip():
        return None
    try:
        return ET.fromstring(payload)
    except ET.ParseError:
        return None


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]


def _child_text(root: ET.Element, name: str) -> str | None:
    for child in root:
        if _local(child.tag) == name:
            return child.text or ""
    return None


def _read_bounded(response: httpx.Response, limit: int) -> bytes | None:
    """The response's body, or ``None`` past ``limit`` bytes."""
    pieces: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes():
        size += len(chunk)
        if size > limit:
            return None
        pieces.append(chunk)
    return b"".join(pieces)


def _signing_refusal(status: int, body: bytes) -> ArchiveSigningError:
    """The refusal the control plane or the relay answered with, in its error envelope."""
    error_type: str | None = None
    message = ""
    try:
        detail = json.loads(body).get("detail")
    except (ValueError, AttributeError):
        detail = None
    error = detail.get("error") if isinstance(detail, dict) else None
    if isinstance(error, dict):
        error_type = str(error.get("type") or "")[:64] or None
        message = str(error.get("message") or "")[:300]
    elif isinstance(detail, str):
        message = detail[:300]
    return ArchiveSigningError(
        f"the control plane did not sign the archive request ({status} {error_type}): {message}",
        status=status,
        error_type=error_type,
    )


def _signed_requests(body: bytes, count: int) -> list[SignedArchiveRequest]:
    try:
        answer = json.loads(body)
    except ValueError:
        raise ArchiveSigningError("the archive relay's answer is not JSON") from None
    requests = answer.get("requests") if isinstance(answer, dict) else None
    if not isinstance(requests, list) or len(requests) != count:
        raise ArchiveSigningError("the control plane answered for other operations than asked")
    return [_signed_request(entry) for entry in requests]


def _signed_request(entry: object) -> SignedArchiveRequest:
    if not isinstance(entry, dict):
        raise ArchiveSigningError("the control plane answered with a malformed signed request")
    method, url, headers, expires_in = (
        entry.get(name) for name in ("method", "url", "headers", "expires_in")
    )
    if (
        not isinstance(method, str)
        or not isinstance(url, str)
        or not isinstance(headers, dict)
        or not all(
            isinstance(name, str) and isinstance(value, str) for name, value in headers.items()
        )
        or isinstance(expires_in, bool)
        or not isinstance(expires_in, int)
        or not 0 < expires_in <= MAX_SIGNED_EXPIRES_S
    ):
        raise ArchiveSigningError("the control plane answered with a malformed signed request")
    return SignedArchiveRequest(method=method, url=url, headers=headers, expires_in=expires_in)
