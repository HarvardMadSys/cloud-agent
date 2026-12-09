"""The control plane's presigned archive requests, checked the way S3 checks them.

Each request is signed by the real SDK with the bucket's credentials, then
sent to :class:`tests.support.fake_s3.FakeS3`, which recomputes the query
signature with botocore's own signer and refuses what S3 would refuse: a
header dropped or changed, an unsigned ``x-amz-*`` header, another method, an
expired URL, a body that is not the checksum's. What reaches its objects is
what the control plane decided.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from botocore.exceptions import ClientError, NoCredentialsError
from tests.support.fake_s3 import ACCESS_KEY_ID, SECRET_ACCESS_KEY, FakeS3

from cloud_agent.sandbox_archive.archive_requests import SigningRequest
from cloud_agent.sandbox_archive.archive_signer import (
    VERSIONING_RECHECK_S,
    VERSIONING_REFUSAL_RECHECK_S,
    ArchiveSigner,
    ArchiveStorageUnavailable,
    ArchiveVersioningDisabled,
    SignedRequest,
)
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

KEY = "cloud-agent/sandbox/v2/" + "d" * 64 + "/g1/" + "c" * 32 + ".oci.tar"
BODY = b"checkpoint bytes"
CHECKSUM = base64.b64encode(hashlib.sha256(BODY).digest()).decode()
METADATA = {
    "archive-phase": "checkpoint",
    "archive-format": "oci-layer-archive-v1",
    "archive-size-bytes": str(len(BODY)),
    "archive-sha256": hashlib.sha256(BODY).hexdigest(),
}


def _policy(bucket: str = "archive-bucket", region: str = "us-west-2") -> SandboxArchivePolicy:
    return SandboxArchivePolicy(
        enabled=True,
        bucket=bucket,
        region=region,
        expected_bucket_owner="123456789012",
        aws_access_key_id=ACCESS_KEY_ID,
        aws_secret_access_key=SECRET_ACCESS_KEY,
        revision=1,
    )


def _put(**changes: Any) -> SigningRequest:
    params = {
        "Bucket": "archive-bucket",
        "Key": KEY,
        "ExpectedBucketOwner": "123456789012",
        "ContentType": "application/x-tar",
        "Metadata": METADATA,
        "ServerSideEncryption": "AES256",
        "IfNoneMatch": "*",
        "ContentLength": len(BODY),
        "ChecksumAlgorithm": "SHA256",
        "ChecksumSHA256": CHECKSUM,
        **changes,
    }
    return SigningRequest("put_object", "PUT", params, needs_versioning=True)


def _send(
    s3: FakeS3,
    signed: SignedRequest,
    *,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
    method: str | None = None,
) -> httpx.Response:
    with httpx.Client(transport=httpx.MockTransport(s3.handle)) as client:
        return client.request(
            method or signed.method,
            signed.url,
            headers=signed.headers if headers is None else headers,
            content=body,
        )


@pytest.fixture
def s3() -> FakeS3:
    return FakeS3(bucket="archive-bucket", region="us-west-2")


def test_a_signed_write_carries_every_condition_and_s3_takes_it_once(s3: FakeS3) -> None:
    signed = ArchiveSigner().sign(_policy(), _put())

    assert signed.method == "PUT"
    assert signed.expires_in == 300
    assert signed.url.startswith(f"https://archive-bucket.s3.us-west-2.amazonaws.com/{KEY}?")
    query = parse_qs(urlsplit(signed.url).query)
    assert query["X-Amz-Expires"] == ["300"]
    assert set(query["X-Amz-SignedHeaders"][0].split(";")) == {"host", *signed.headers}
    assert signed.headers == {
        "content-length": str(len(BODY)),
        "content-type": "application/x-tar",
        "if-none-match": "*",
        "x-amz-checksum-sha256": CHECKSUM,
        "x-amz-expected-bucket-owner": "123456789012",
        "x-amz-meta-archive-format": "oci-layer-archive-v1",
        "x-amz-meta-archive-phase": "checkpoint",
        "x-amz-meta-archive-sha256": METADATA["archive-sha256"],
        "x-amz-meta-archive-size-bytes": str(len(BODY)),
        "x-amz-sdk-checksum-algorithm": "SHA256",
        "x-amz-server-side-encryption": "AES256",
    }

    assert _send(s3, signed, body=BODY).status_code == 200
    stored = s3.current(KEY)
    assert stored is not None and stored.body == BODY
    assert stored.metadata == METADATA
    assert stored.encryption == {"x-amz-server-side-encryption": "AES256"}
    # Written once: the same URL replayed finds the object and is refused.
    assert _send(s3, signed, body=BODY).status_code == 412


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(lambda h: h.pop("if-none-match"), id="drops-the-condition"),
        pytest.param(lambda h: h.pop("x-amz-server-side-encryption"), id="drops-encryption"),
        pytest.param(lambda h: h.pop("x-amz-expected-bucket-owner"), id="drops-the-owner"),
        pytest.param(
            lambda h: h.update({"x-amz-meta-archive-phase": "final"}), id="changes-metadata"
        ),
        pytest.param(
            lambda h: h.update({"x-amz-checksum-sha256": base64.b64encode(b"\0" * 32).decode()}),
            id="changes-the-checksum",
        ),
        pytest.param(
            lambda h: h.update({"x-amz-acl": "public-read"}), id="adds-an-unsigned-header"
        ),
    ],
)
def test_a_request_that_drops_changes_or_adds_a_header_is_refused(s3: FakeS3, tamper) -> None:
    signed = ArchiveSigner().sign(_policy(), _put())
    headers = dict(signed.headers)
    tamper(headers)

    response = _send(s3, signed, body=BODY, headers=headers)

    assert response.status_code == 403
    assert s3.current(KEY) is None


def test_another_body_another_method_or_an_expired_url_is_refused(s3: FakeS3) -> None:
    signed = ArchiveSigner().sign(_policy(), _put())

    assert _send(s3, signed, body=b"X" * len(BODY)).status_code == 400
    assert s3.refused[-1][0] == "BadDigest"
    assert _send(s3, signed, body=BODY, method="POST").status_code == 403
    # The length is signed too; the fake refuses another one outright.
    assert _send(s3, signed, body=BODY + b"!").status_code == 400
    s3.clock = lambda: 4_102_444_800.0  # 2100-01-01
    assert _send(s3, signed, body=BODY).status_code == 403
    assert s3.refused[-1] == ("AccessDenied", "Request has expired")
    assert s3.current(KEY) is None


def test_a_read_signs_its_version_range_and_condition(s3: FakeS3) -> None:
    signer = ArchiveSigner()
    assert _send(s3, signer.sign(_policy(), _put()), body=BODY).status_code == 200
    stored = s3.current(KEY)
    assert stored is not None
    read = signer.sign(
        _policy(),
        SigningRequest(
            "get_object",
            "GET",
            {
                "Bucket": "archive-bucket",
                "Key": KEY,
                "VersionId": stored.version_id,
                "Range": "bytes=2-5",
                "IfMatch": stored.etag,
            },
        ),
    )

    assert read.headers == {"range": "bytes=2-5", "if-match": stored.etag}
    response = _send(s3, read)
    assert response.status_code == 206
    assert response.content == BODY[2:6]
    assert response.headers["x-amz-version-id"] == stored.version_id
    assert _send(s3, read, headers={**read.headers, "range": "bytes=0-15"}).status_code == 403
    tampered = read.url.replace(stored.version_id, "version-999")
    assert _send(s3, SignedRequest("GET", tampered, read.headers, 300)).status_code == 403


def test_a_multipart_upload_is_signed_step_by_step(s3: FakeS3) -> None:
    signer = ArchiveSigner()
    policy = _policy()
    common = {"Bucket": "archive-bucket", "Key": KEY}
    s3.min_part_bytes = 1
    created = _send(
        s3,
        signer.sign(
            policy,
            SigningRequest(
                "create_multipart_upload",
                "POST",
                {
                    **common,
                    "ContentType": "application/x-tar",
                    "Metadata": METADATA,
                    "ServerSideEncryption": "AES256",
                    "ChecksumAlgorithm": "SHA256",
                },
            ),
        ),
    )
    assert created.status_code == 200
    upload_id = created.text.split("<UploadId>")[1].split("</UploadId>")[0]
    halves = (BODY[:8], BODY[8:])
    listed = []
    for number, half in enumerate(halves, start=1):
        checksum = base64.b64encode(hashlib.sha256(half).digest()).decode()
        part = signer.sign(
            policy,
            SigningRequest(
                "upload_part",
                "PUT",
                {
                    **common,
                    "UploadId": upload_id,
                    "PartNumber": number,
                    "ContentLength": len(half),
                    "ChecksumAlgorithm": "SHA256",
                    "ChecksumSHA256": checksum,
                },
            ),
        )
        # The other half has the same length, so only its checksum tells.
        assert _send(s3, part, body=halves[2 - number]).status_code == 400
        assert s3.refused[-1][0] == "BadDigest"
        sent = _send(s3, part, body=half)
        assert sent.status_code == 200
        listed.append((number, sent.headers["etag"], checksum))
    complete = signer.sign(
        policy,
        SigningRequest(
            "complete_multipart_upload",
            "POST",
            {**common, "UploadId": upload_id, "IfNoneMatch": "*"},
        ),
    )
    assert complete.headers == {"if-none-match": "*"}
    xml = "".join(
        f"<Part><PartNumber>{n}</PartNumber><ETag>{e}</ETag><ChecksumSHA256>{c}</ChecksumSHA256></Part>"
        for n, e, c in listed
    )
    done = _send(
        s3,
        complete,
        body=f"<CompleteMultipartUpload>{xml}</CompleteMultipartUpload>".encode(),
    )

    assert done.status_code == 200
    stored = s3.current(KEY)
    assert stored is not None and stored.body == BODY
    assert stored.metadata == METADATA


@pytest.mark.parametrize(
    ("bucket", "region", "prefix"),
    [
        ("archive-bucket", "us-east-1", "https://archive-bucket.s3.us-east-1.amazonaws.com/"),
        ("archive.bucket", "eu-west-1", "https://s3.eu-west-1.amazonaws.com/archive.bucket/"),
    ],
)
def test_requests_go_to_the_buckets_regional_endpoint(bucket: str, region: str, prefix: str):
    policy = _policy(bucket=bucket, region=region)
    signed = ArchiveSigner().sign(
        policy, SigningRequest("head_object", "HEAD", {"Bucket": bucket, "Key": KEY})
    )

    assert signed.url.startswith(prefix + KEY + "?")
    s3 = FakeS3(bucket=bucket, region=region)
    assert _send(s3, signed).status_code == 404
    assert s3.refused[-1][0] == "NoSuchKey"


def test_an_endpoint_override_in_the_environment_does_not_redirect_archives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_ENDPOINT_URL", "https://elsewhere.example")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://elsewhere.example")

    signed = ArchiveSigner().sign(
        _policy(), SigningRequest("head_object", "HEAD", {"Bucket": "archive-bucket", "Key": KEY})
    )

    assert urlsplit(signed.url).hostname == "archive-bucket.s3.us-west-2.amazonaws.com"


def test_signing_without_credentials_is_unavailable_not_an_error_page() -> None:
    class Unsigned:
        meta = type("Meta", (), {"events": type("Events", (), {"register": print})()})()

        def generate_presigned_url(self, **_kwargs: Any) -> str:
            raise NoCredentialsError()

    signer = ArchiveSigner(client_factory=lambda _policy: Unsigned())

    with pytest.raises(ArchiveStorageUnavailable):
        signer.sign(_policy(), _put())


# ── Bucket versioning ──────────────────────────────────────────────────


class VersioningClient:
    """Answers ``GetBucketVersioning`` from a list, recording each call."""

    def __init__(self, *answers: dict[str, Any] | Exception) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []
        self.meta = type("Meta", (), {"events": type("Events", (), {"register": print})()})()

    def get_bucket_versioning(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _versioning_signer(client: VersioningClient, now: list[float]) -> ArchiveSigner:
    return ArchiveSigner(client_factory=lambda _policy: client, clock=lambda: now[0])


def test_enabled_versioning_is_confirmed_once_a_minute() -> None:
    client = VersioningClient({"Status": "Enabled"}, {"Status": "Enabled"})
    now = [100.0]
    signer = _versioning_signer(client, now)

    signer.require_versioning(_policy())
    now[0] += VERSIONING_RECHECK_S - 1
    signer.require_versioning(_policy())
    assert client.calls == [{"Bucket": "archive-bucket", "ExpectedBucketOwner": "123456789012"}]
    now[0] += 2
    signer.require_versioning(_policy())
    assert len(client.calls) == 2


@pytest.mark.parametrize("answer", [{}, {"Status": "Suspended"}])
def test_a_bucket_without_versioning_refuses_writes_and_is_asked_again_soon(answer) -> None:
    client = VersioningClient(answer, {"Status": "Enabled"})
    now = [100.0]
    signer = _versioning_signer(client, now)

    for _ in range(2):
        with pytest.raises(ArchiveVersioningDisabled):
            signer.require_versioning(_policy())
    assert len(client.calls) == 1
    now[0] += VERSIONING_REFUSAL_RECHECK_S
    signer.require_versioning(_policy())
    assert len(client.calls) == 2


def test_an_unreachable_bucket_is_unavailable_and_not_remembered() -> None:
    denied = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "no"}}, "GetBucketVersioning"
    )
    client = VersioningClient(denied, {"Status": "Enabled"})
    signer = _versioning_signer(client, [100.0])

    with pytest.raises(ArchiveStorageUnavailable):
        signer.require_versioning(_policy())
    signer.require_versioning(_policy())
    assert len(client.calls) == 2


def test_another_bucket_is_asked_about_on_its_own() -> None:
    client = VersioningClient({"Status": "Enabled"}, {"Status": "Suspended"})
    signer = _versioning_signer(client, [100.0])

    signer.require_versioning(_policy())
    with pytest.raises(ArchiveVersioningDisabled):
        signer.require_versioning(_policy(bucket="other-bucket"))
    assert [call["Bucket"] for call in client.calls] == ["archive-bucket", "other-bucket"]
