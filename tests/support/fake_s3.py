"""An S3 bucket that checks each presigned request the way S3 does, then serves it.

Hosts reach archive objects only through requests the control plane presigned,
and what makes that safe is S3's own checking. So this stand-in checks the
same things, in the same order, before it touches an object:

* the query signature, recomputed with botocore's own SigV4 signer from the
  bucket's credentials and the request as received: its method, path and
  query, and the headers it names as signed. A changed method, key or query
  value, or a signed header dropped or altered, is refused as S3 refuses it;
* that every ``x-amz-*`` header sent is among the signed ones;
* the credential scope and the expiry, against this bucket's clock, and that
  no request is valid for longer than the control plane promises;
* then what S3 enforces itself: ``If-None-Match: *``, the SHA-256 checksum of
  a body and of each part, a multipart upload's part list, ``If-Match``,
  object versions, ranges, and the expected bucket owner.

It answers with S3's status codes, headers and XML bodies, as an
``httpx.MockTransport`` handler, so a client under test meets the answers it
would meet from S3 on every path it takes.

The control plane's own calls go through :func:`serve_sdk`, which has a boto3
client's requests answered here. The SDK signs those itself, in a header, so
only what S3 enforces after authentication is checked for them.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import itertools
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx
from botocore.auth import S3SigV4QueryAuth
from botocore.awsrequest import AWSRequest, AWSResponse
from botocore.credentials import Credentials

if TYPE_CHECKING:
    from collections.abc import Callable

#: AWS's documentation example key, which the credential scan allows.
ACCESS_KEY_ID = "AKIAIOSFODNN7EXAMPLE"
SECRET_ACCESS_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
#: S3's smallest part, except for an upload's last.
MIN_PART_BYTES = 5 * 1024 * 1024
#: The most one PUT stores, as an object or as a part.
MAX_PUT_BYTES = 5 * 1024**3
#: The longest a presigned archive request may be valid for, as promised.
MAX_EXPIRES_S = 300

_NS = "http://s3.amazonaws.com/doc/2006-03-01/"
_AUTH_PARAMS = (
    "X-Amz-Algorithm",
    "X-Amz-Credential",
    "X-Amz-Date",
    "X-Amz-Expires",
    "X-Amz-SignedHeaders",
    "X-Amz-Signature",
)
_RANGE = re.compile(r"bytes=(\d+)-(\d+)")


class S3Refusal(Exception):
    """An error S3 would answer with."""

    def __init__(self, status: int, code: str, message: str = "") -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message

    def response(self, method: str) -> httpx.Response:
        if method == "HEAD":
            return httpx.Response(self.status)
        return httpx.Response(
            self.status,
            headers={"Content-Type": "application/xml"},
            content=_error_xml(self.code, self.message),
        )


def _no_access() -> S3Refusal:
    return S3Refusal(403, "AccessDenied", "Access Denied")


@dataclass
class StoredObject:
    """One version of one key."""

    body: bytes
    version_id: str
    etag: str
    content_type: str
    metadata: dict[str, str]
    checksum_sha256: str | None
    encryption: dict[str, str]
    delete_marker: bool = False


@dataclass
class _Upload:
    key: str
    content_type: str
    metadata: dict[str, str]
    encryption: dict[str, str]
    checksum_algorithm: str | None
    #: Each part's body, ETag and SHA-256 checksum, by part number.
    parts: dict[int, tuple[bytes, str, str | None]] = field(default_factory=dict)


@dataclass
class FakeS3:
    """One versioned bucket behind its regional endpoint."""

    bucket: str
    region: str
    owner: str = "123456789012"
    access_key_id: str = ACCESS_KEY_ID
    secret_access_key: str = SECRET_ACCESS_KEY
    clock: Callable[[], float] = time.time
    versioning: bool = True
    min_part_bytes: int = MIN_PART_BYTES
    max_put_bytes: int = MAX_PUT_BYTES
    #: Answer the next completion with an error inside a 200, as S3 may.
    complete_error: str | None = None
    #: How many completions get a 409, as while another write of their key is under way. S3 then
    #: wants a new upload with all its parts.
    complete_conflicts: int = 0
    #: Whether the credential may list the bucket. S3 tells one that may not nothing of a missing
    #: key: it answers 403 where it would answer 404.
    may_list: bool = True
    versions: dict[str, list[StoredObject]] = field(default_factory=dict)
    uploads: dict[str, _Upload] = field(default_factory=dict)
    #: ``(operation, key, status)`` of every request that passed authentication.
    served: list[tuple[str, str, int]] = field(default_factory=list)
    #: ``(code, message)`` of every refusal, authentication's included.
    refused: list[tuple[str, str]] = field(default_factory=list)
    _ids: itertools.count[int] = field(default_factory=lambda: itertools.count(1))

    def handle(self, request: httpx.Request, *, presigned: bool = True) -> httpx.Response:
        """Authenticate one request as S3 does, then carry it out."""
        request.read()
        try:
            key, query = self._authenticate(request) if presigned else self._target(request)
            owner = request.headers.get("x-amz-expected-bucket-owner")
            if owner is not None and owner != self.owner:
                raise S3Refusal(403, "AccessDenied", "the bucket has another owner")
            operation = _operation(request.method, query)
            response: httpx.Response = getattr(self, f"_{operation}")(request, key, query)
        except S3Refusal as refusal:
            self.refused.append((refusal.code, refusal.message))
            return refusal.response(request.method)
        self.served.append((operation, key, response.status_code))
        return response

    def current(self, key: str) -> StoredObject | None:
        """The key's current version, or ``None`` when it has none."""
        versions = self.versions.get(key) or []
        return versions[-1] if versions and not versions[-1].delete_marker else None

    # -- authentication

    def _authenticate(self, request: httpx.Request) -> tuple[str, dict[str, str]]:
        parts = urlsplit(str(request.url))
        if parts.scheme != "https":
            raise S3Refusal(400, "InvalidRequest", "archive requests go over HTTPS")
        key = unquote(self._raw_key(parts.hostname or "", parts.path))
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        query = dict(pairs)
        if len(query) != len(pairs) or any(name not in query for name in _AUTH_PARAMS):
            raise S3Refusal(403, "AccessDenied", "query-string authentication is incomplete")
        if query["X-Amz-Algorithm"] != "AWS4-HMAC-SHA256":
            raise S3Refusal(400, "AuthorizationQueryParametersError", "unsupported algorithm")
        expires = int(query["X-Amz-Expires"])
        if not 1 <= expires <= MAX_EXPIRES_S:
            raise S3Refusal(400, "AuthorizationQueryParametersError", f"expires in {expires} s")
        signed_at = datetime.strptime(query["X-Amz-Date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        if self.clock() > signed_at.timestamp() + expires:
            raise S3Refusal(403, "AccessDenied", "Request has expired")
        names = query["X-Amz-SignedHeaders"].split(";")
        unsigned = [
            name for name in request.headers if name.startswith("x-amz-") and name not in names
        ]
        if "host" not in names or unsigned:
            raise S3Refusal(403, "AccessDenied", f"headers not signed: {unsigned or ['host']}")
        signed_headers = {}
        for name in names:
            values = request.headers.get_list(name)
            if not values:
                raise S3Refusal(403, "SignatureDoesNotMatch", f"signed header {name} is missing")
            signed_headers[name] = ",".join(values)
        aws_request = AWSRequest(
            method=request.method,
            url=f"{parts.scheme}://{parts.netloc}{parts.path}",
            headers=signed_headers,
            params=[(name, value) for name, value in pairs if name != "X-Amz-Signature"],
        )
        aws_request.context["timestamp"] = query["X-Amz-Date"]
        signer = S3SigV4QueryAuth(
            Credentials(self.access_key_id, self.secret_access_key), "s3", self.region, expires
        )
        if signer.scope(aws_request) != query["X-Amz-Credential"]:
            raise S3Refusal(403, "SignatureDoesNotMatch", "the credential scope differs")
        canonical = signer.canonical_request(aws_request)
        expected = signer.signature(signer.string_to_sign(aws_request, canonical), aws_request)
        if not hmac.compare_digest(expected, query["X-Amz-Signature"]):
            raise S3Refusal(403, "SignatureDoesNotMatch", "the signature differs")
        return key, {name: value for name, value in pairs if not name.startswith("X-Amz-")}

    def _target(self, request: httpx.Request) -> tuple[str, dict[str, str]]:
        """The key and query of a request the SDK signed in its ``Authorization`` header."""
        if f"Credential={self.access_key_id}/" not in request.headers.get("authorization", ""):
            raise S3Refusal(403, "InvalidAccessKeyId")
        parts = urlsplit(str(request.url))
        key = unquote(self._raw_key(parts.hostname or "", parts.path))
        return key, dict(parse_qsl(parts.query, keep_blank_values=True))

    def _raw_key(self, hostname: str, path: str) -> str:
        if hostname == f"{self.bucket}.s3.{self.region}.amazonaws.com":
            return path.removeprefix("/")
        if hostname == f"s3.{self.region}.amazonaws.com" and path.startswith(f"/{self.bucket}/"):
            return path.removeprefix(f"/{self.bucket}/")
        raise S3Refusal(301, "PermanentRedirect", f"{hostname} is not this bucket's endpoint")

    # -- objects

    def _version(self, key: str, version_id: str | None) -> StoredObject:
        if version_id is None:
            current = self.current(key)
            if current is None:
                raise S3Refusal(404, "NoSuchKey") if self.may_list else _no_access()
            return current
        for stored in self.versions.get(key) or []:
            if stored.version_id == version_id:
                if stored.delete_marker:
                    raise S3Refusal(405, "MethodNotAllowed", "the version is a delete marker")
                return stored
        raise S3Refusal(404, "NoSuchVersion") if self.may_list else _no_access()

    def _store(
        self, key: str, body: bytes, *, etag: str, checksum: str | None, upload: _Upload
    ) -> StoredObject:
        version_id = f"version-{next(self._ids)}" if self.versioning else "null"
        stored = StoredObject(
            body=body,
            version_id=version_id,
            etag=etag,
            content_type=upload.content_type,
            metadata=upload.metadata,
            checksum_sha256=checksum,
            encryption=upload.encryption,
        )
        if self.versioning:
            self.versions.setdefault(key, []).append(stored)
        else:
            self.versions[key] = [stored]
        return stored

    def _head_object(
        self, request: httpx.Request, key: str, query: dict[str, str]
    ) -> httpx.Response:
        stored = self._version(key, query.get("versionId"))
        headers = {**_object_headers(stored), "Content-Length": str(len(stored.body))}
        if request.headers.get("x-amz-checksum-mode") == "ENABLED" and stored.checksum_sha256:
            headers["x-amz-checksum-sha256"] = stored.checksum_sha256
            headers["x-amz-checksum-type"] = _checksum_type(stored.checksum_sha256)
        return httpx.Response(200, headers=headers)

    def _get_object(
        self, request: httpx.Request, key: str, query: dict[str, str]
    ) -> httpx.Response:
        stored = self._version(key, query.get("versionId"))
        if_match = request.headers.get("if-match")
        if if_match is not None and if_match != stored.etag:
            raise S3Refusal(412, "PreconditionFailed", "If-Match")
        headers = _object_headers(stored)
        requested = request.headers.get("range")
        if requested is None:
            return httpx.Response(200, headers=headers, content=stored.body)
        matched = _RANGE.fullmatch(requested)
        size = len(stored.body)
        if matched is None or int(matched[1]) >= size or int(matched[1]) > int(matched[2]):
            raise S3Refusal(416, "InvalidRange")
        start, end = int(matched[1]), min(int(matched[2]), size - 1)
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return httpx.Response(206, headers=headers, content=stored.body[start : end + 1])

    def _put_object(
        self, request: httpx.Request, key: str, _query: dict[str, str]
    ) -> httpx.Response:
        body = self._exact_body(request)
        checksum = _checked_checksum(request, body)
        self._check_absent(request, key)
        stored = self._store(
            key, body, etag=_etag(body), checksum=checksum, upload=_written(request, key)
        )
        headers = {"ETag": stored.etag, "x-amz-version-id": stored.version_id, **stored.encryption}
        if checksum is not None:
            headers["x-amz-checksum-sha256"] = checksum
        return httpx.Response(200, headers=headers)

    def _delete_object(
        self, _request: httpx.Request, key: str, query: dict[str, str]
    ) -> httpx.Response:
        version_id = query.get("versionId")
        versions = self.versions.setdefault(key, [])
        if version_id is not None:
            versions[:] = [stored for stored in versions if stored.version_id != version_id]
            return httpx.Response(204, headers={"x-amz-version-id": version_id})
        marker = StoredObject(b"", f"version-{next(self._ids)}", "", "", {}, None, {}, True)
        versions.append(marker)
        headers = {"x-amz-delete-marker": "true", "x-amz-version-id": marker.version_id}
        return httpx.Response(204, headers=headers)

    def _exact_body(self, request: httpx.Request) -> bytes:
        body = request.content
        declared = request.headers.get("content-length")
        if declared is None or int(declared) != len(body):
            raise S3Refusal(400, "IncompleteBody", "the body is not its declared length")
        if len(body) > self.max_put_bytes:
            raise S3Refusal(400, "EntityTooLarge", "one PUT stores at most 5 GiB")
        return body

    def _check_absent(self, request: httpx.Request, key: str) -> None:
        condition = request.headers.get("if-none-match")
        if condition is not None and condition != "*":
            raise S3Refusal(501, "NotImplemented", "If-None-Match takes only *")
        if condition == "*" and self.current(key) is not None:
            raise S3Refusal(412, "PreconditionFailed", "At least one of the pre-conditions failed")

    # -- multipart uploads

    def _create_multipart_upload(
        self, request: httpx.Request, key: str, _query: dict[str, str]
    ) -> httpx.Response:
        upload_id = f"upload-{next(self._ids)}"
        self.uploads[upload_id] = _written(request, key)
        result = _xml(
            "InitiateMultipartUploadResult", Bucket=self.bucket, Key=key, UploadId=upload_id
        )
        return httpx.Response(200, headers=self.uploads[upload_id].encryption, content=result)

    def _upload(self, key: str, query: dict[str, str]) -> _Upload:
        upload = self.uploads.get(query.get("uploadId", ""))
        if upload is None or upload.key != key:
            raise S3Refusal(404, "NoSuchUpload")
        return upload

    def _upload_part(
        self, request: httpx.Request, key: str, query: dict[str, str]
    ) -> httpx.Response:
        upload = self._upload(key, query)
        number = int(query.get("partNumber", "0"))
        if not 1 <= number <= 10_000:
            raise S3Refusal(400, "InvalidArgument", "part number")
        body = self._exact_body(request)
        checksum = _checked_checksum(request, body)
        if upload.checksum_algorithm == "SHA256" and checksum is None:
            raise S3Refusal(400, "InvalidRequest", "each part of this upload needs its SHA-256")
        upload.parts[number] = (body, _etag(body), checksum)
        headers = {"ETag": _etag(body), **({"x-amz-checksum-sha256": checksum} if checksum else {})}
        return httpx.Response(200, headers=headers)

    def _complete_multipart_upload(
        self, request: httpx.Request, key: str, query: dict[str, str]
    ) -> httpx.Response:
        upload = self._upload(key, query)
        listed = _listed_parts(request.content)
        numbers = [number for number, _etag_value, _checksum in listed]
        if not listed or numbers != sorted(set(numbers)):
            raise S3Refusal(400, "InvalidPartOrder")
        bodies, checksums, digests = [], [], []
        for index, (number, listed_etag, listed_checksum) in enumerate(listed):
            stored = upload.parts.get(number)
            if stored is None or stored[1] != listed_etag:
                raise S3Refusal(400, "InvalidPart", f"part {number}")
            if upload.checksum_algorithm == "SHA256" and listed_checksum != stored[2]:
                raise S3Refusal(400, "InvalidPart", f"part {number}'s checksum")
            if index < len(listed) - 1 and len(stored[0]) < self.min_part_bytes:
                raise S3Refusal(400, "EntityTooSmall", f"part {number}")
            if upload.checksum_algorithm and number != index + 1:
                # What S3 documents for a composite checksum over parts with a gap.
                raise S3Refusal(500, "InternalError", "part numbers must be consecutive from 1")
            bodies.append(stored[0])
            checksums.append(base64.b64decode(stored[2] or ""))
            digests.append(hashlib.md5(stored[0], usedforsecurity=False).digest())
        stated = request.headers.get("x-amz-mp-object-size")
        if stated is not None and int(stated) != sum(len(body) for body in bodies):
            raise S3Refusal(400, "InvalidRequest", "x-amz-mp-object-size is not the parts' size")
        self._check_absent(request, key)
        if self.complete_conflicts:
            self.complete_conflicts -= 1
            raise S3Refusal(409, "ConditionalRequestConflict", "a conflicting operation occurred")
        if self.complete_error is not None:
            code, self.complete_error = self.complete_error, None
            return httpx.Response(200, content=_error_xml(code, "completion failed"))
        composite = base64.b64encode(hashlib.sha256(b"".join(checksums)).digest()).decode()
        checksum = f"{composite}-{len(listed)}" if upload.checksum_algorithm else None
        etag = (
            f'"{hashlib.md5(b"".join(digests), usedforsecurity=False).hexdigest()}-{len(listed)}"'
        )
        stored_object = self._store(
            key, b"".join(bodies), etag=etag, checksum=checksum, upload=upload
        )
        del self.uploads[query["uploadId"]]
        fields = {"Bucket": self.bucket, "Key": key, "ETag": etag}
        if checksum is not None:
            fields["ChecksumSHA256"] = checksum
            fields["ChecksumType"] = _checksum_type(checksum)
        headers = {"x-amz-version-id": stored_object.version_id, **upload.encryption}
        return httpx.Response(
            200, headers=headers, content=_xml("CompleteMultipartUploadResult", **fields)
        )

    def _abort_multipart_upload(
        self, _request: httpx.Request, key: str, query: dict[str, str]
    ) -> httpx.Response:
        self._upload(key, query)
        del self.uploads[query["uploadId"]]
        return httpx.Response(204)


def serve_sdk(bucket: FakeS3, client: Any) -> None:
    """Have ``bucket`` answer every request the boto3 ``client`` sends."""

    def answer(request: Any, **_kwargs: Any) -> AWSResponse:
        body = request.body or b""
        response = bucket.handle(
            httpx.Request(
                request.method,
                request.url,
                headers={
                    name: value.decode() if isinstance(value, bytes) else str(value)
                    for name, value in request.headers.items()
                    if name.lower() != "transfer-encoding"
                },
                content=body if isinstance(body, bytes) else body.read(),
            ),
            presigned=False,
        )
        return _SdkResponse(request.url, response.status_code, response.headers, response.content)

    client.meta.events.register("before-send.s3", answer)


class _SdkResponse(AWSResponse):
    """An answer the SDK reads as one that came over its own connection."""

    def __init__(self, url: str, status: int, headers: httpx.Headers, content: bytes) -> None:
        super().__init__(url, status, headers, None)
        self._content = content


def _checksum_type(checksum: str) -> str:
    """A composite checksum ends with the number of parts."""
    return "COMPOSITE" if "-" in checksum else "FULL_OBJECT"


def _operation(method: str, query: dict[str, str]) -> str:
    if method in ("HEAD", "GET"):
        return f"{method.lower()}_object"
    if method == "PUT":
        return "upload_part" if "uploadId" in query else "put_object"
    if method == "POST" and "uploads" in query:
        return "create_multipart_upload"
    if method == "POST" and "uploadId" in query:
        return "complete_multipart_upload"
    if method == "DELETE":
        return "abort_multipart_upload" if "uploadId" in query else "delete_object"
    raise S3Refusal(405, "MethodNotAllowed")


def _written(request: httpx.Request, key: str) -> _Upload:
    """What a write states about its object, read from its headers."""
    return _Upload(
        key=key,
        content_type=request.headers.get("content-type", "binary/octet-stream"),
        metadata={
            name.removeprefix("x-amz-meta-"): value
            for name, value in request.headers.items()
            if name.startswith("x-amz-meta-")
        },
        encryption={
            name: value
            for name, value in request.headers.items()
            if name.startswith("x-amz-server-side-encryption")
        },
        checksum_algorithm=request.headers.get("x-amz-checksum-algorithm")
        or request.headers.get("x-amz-sdk-checksum-algorithm"),
    )


def _checked_checksum(request: httpx.Request, body: bytes) -> str | None:
    checksum = request.headers.get("x-amz-checksum-sha256")
    if (
        checksum is not None
        and checksum != base64.b64encode(hashlib.sha256(body).digest()).decode()
    ):
        raise S3Refusal(
            400, "BadDigest", "The SHA256 you specified did not match the calculated checksum."
        )
    return checksum


def _etag(body: bytes) -> str:
    return f'"{hashlib.md5(body, usedforsecurity=False).hexdigest()}"'


def _object_headers(stored: StoredObject) -> dict[str, str]:
    return {
        "ETag": stored.etag,
        "Content-Type": stored.content_type,
        "x-amz-version-id": stored.version_id,
        **{f"x-amz-meta-{name}": value for name, value in stored.metadata.items()},
        **stored.encryption,
    }


def _listed_parts(body: bytes) -> list[tuple[int, str, str | None]]:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise S3Refusal(400, "MalformedXML") from None
    listed = []
    for part in root:
        values = {child.tag.removeprefix(f"{{{_NS}}}"): child.text or "" for child in part}
        listed.append((int(values["PartNumber"]), values["ETag"], values.get("ChecksumSHA256")))
    return listed


def _xml(root: str, **fields: str) -> bytes:
    element = ET.Element(root, xmlns=_NS)
    for name, value in fields.items():
        ET.SubElement(element, name).text = value
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(element)


def _error_xml(code: str, message: str) -> bytes:
    element = ET.Element("Error")
    ET.SubElement(element, "Code").text = code
    ET.SubElement(element, "Message").text = message
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(element)
