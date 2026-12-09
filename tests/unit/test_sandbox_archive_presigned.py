"""The sandbox manager's S3 client, through the archive relay and the control plane.

Each request the client sends here was signed by the control plane's own route
(:mod:`tests.support.archive_requests`), reached through the archive relay as
on a host, and goes to :class:`tests.support.fake_s3.FakeS3`, which checks every
signature, signed header and expiry as S3 does, and enforces conditions,
checksums and versions. So these tests show what a host meets end to end: what
S3 stores, the answers in boto3's shapes, and which failures read as S3's own.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from dataclasses import dataclass, replace
from typing import Any

import httpx
import pytest
from tests.support.archive_requests import (
    MANAGER_TOKEN,
    POLICY,
    ArchiveHostStore,
    CountingSigner,
    StubVersioning,
    relayed_signer,
)
from tests.support.fake_s3 import FakeS3, StoredObject

from cloud_agent.api import host_archive_requests
from cloud_agent.schemas.archive_requests import ARCHIVE_REQUEST_EXPIRES_S, MAX_ARCHIVE_OPERATIONS
from cloud_agent_host import archive_relay
from cloud_agent_host.archive import sandbox_archive_presigned as presigned
from cloud_agent_host.archive.sandbox_archive_presigned import (
    ARCHIVE_RELAY_URL,
    FRESH_MARGIN_S,
    ArchiveSigningError,
    PresignedS3ArchiveClient,
    RelayArchiveSigner,
    S3ArchiveError,
    S3ArchiveUnreachable,
    SignedArchiveRequest,
)
from cloud_agent_host.archive.sandbox_archive_s3 import (
    _is_not_found,
    _is_precondition_failure,
    checkpoint_object_key,
    is_sandbox_archive_conditional_conflict,
    lifecycle_object_key,
)
from cloud_agent_host.logging_utils import configure_process_logging
from cloud_agent_shared.environment_snapshots import owner_hash, snapshot_object_key
from cloud_agent_shared.sandbox_archive_keys import object_format

BUCKET = POLICY.bucket
SANDBOX = "asbx_one"
CHECKPOINT = checkpoint_object_key(sandbox_id=SANDBOX, generation=1, checkpoint_id="c" * 32)
INITIAL, FINAL = (
    lifecycle_object_key(
        namespace_sha256=hashlib.sha256(b"host-namespace").hexdigest(),
        sandbox_sha256=hashlib.sha256(SANDBOX.encode()).hexdigest(),
        generation=1,
        phase=phase,
    )
    for phase in ("initial", "final")
)
SNAPSHOT = snapshot_object_key(owner_hash("user-1"), "d" * 32)


def _checksum(body: bytes) -> str:
    return base64.b64encode(hashlib.sha256(body).digest()).decode()


def _write(key: str, phase: str, body: bytes) -> dict[str, Any]:
    """A single write's arguments, as the uploader passes them."""
    content_type, archive_format = object_format(phase)  # type: ignore[arg-type]
    return {
        "Bucket": BUCKET,
        "Key": key,
        "ContentType": content_type,
        "Metadata": {
            "archive-phase": phase,
            "archive-format": archive_format,
            "archive-size-bytes": str(len(body)),
            "archive-sha256": hashlib.sha256(body).hexdigest(),
        },
        "ServerSideEncryption": "AES256",
        **({"IfNoneMatch": "*"} if phase != "final" else {}),
        "Body": body,
        "ContentLength": len(body),
        "ChecksumAlgorithm": "SHA256",
        "ChecksumSHA256": _checksum(body),
    }


def _part(upload_id: str, key: str, number: int, chunk: bytes) -> dict[str, Any]:
    return {
        "Bucket": BUCKET,
        "Key": key,
        "UploadId": upload_id,
        "PartNumber": number,
        "ContentLength": len(chunk),
        "ChecksumAlgorithm": "SHA256",
        "ChecksumSHA256": _checksum(chunk),
    }


@dataclass
class Chain:
    client: PresignedS3ArchiveClient
    signer: CountingSigner
    s3: FakeS3
    store: ArchiveHostStore
    now: list[float]

    def with_transport(self, handler: Any) -> PresignedS3ArchiveClient:
        """Another client on the same signer, whose S3 requests go to ``handler``."""
        return PresignedS3ArchiveClient(self.signer, transport=httpx.MockTransport(handler))

    def multipart(self, key: str, phase: str, chunks: list[bytes]) -> tuple[str, list[dict]]:
        """Create an upload and send ``chunks`` as its parts, named ahead."""
        whole = _write(key, phase, b"".join(chunks))
        created = self.client.create_multipart_upload(
            **{name: whole[name] for name in ("Bucket", "Key", "ContentType", "Metadata")},
            ServerSideEncryption="AES256",
            ChecksumAlgorithm="SHA256",
        )
        upload_id = created["UploadId"]
        calls = [
            ("upload_part", _part(upload_id, key, number, chunk))
            for number, chunk in enumerate(chunks, start=1)
        ]
        parts = []
        with self.client.planned(calls):
            for (_action, call), chunk in zip(calls, chunks, strict=True):
                sent = self.client.upload_part(**call, Body=chunk)
                parts.append(
                    {
                        "ETag": sent["ETag"],
                        "PartNumber": call["PartNumber"],
                        "ChecksumSHA256": sent["ChecksumSHA256"],
                    }
                )
        return upload_id, parts


@pytest.fixture
def chain(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "unit-test-control-secret")
    from cloud_agent.tokens import mint_host_token

    credential = mint_host_token(host="runner-a")
    store = ArchiveHostStore(credential)
    s3 = FakeS3(bucket=BUCKET, region=POLICY.region, min_part_bytes=4)
    now = [1000.0]
    with relayed_signer(store, StubVersioning(), credential) as signer:
        client = PresignedS3ArchiveClient(
            signer, transport=httpx.MockTransport(s3.handle), clock=lambda: now[0]
        )
        yield Chain(client, signer, s3, store, now)
        client.close()


def test_the_hosts_bounds_mirror_the_control_planes() -> None:
    assert presigned.MAX_SIGNED_OPERATIONS == MAX_ARCHIVE_OPERATIONS
    assert presigned.MAX_SIGNED_EXPIRES_S == ARCHIVE_REQUEST_EXPIRES_S
    assert presigned.SIGNING_WINDOW <= MAX_ARCHIVE_OPERATIONS
    assert FRESH_MARGIN_S < ARCHIVE_REQUEST_EXPIRES_S
    assert archive_relay.UPSTREAM_PATH in {
        route.path for route in host_archive_requests.router.routes
    }


def test_a_write_and_its_metadata_come_back_as_boto3_answers_them(chain: Chain) -> None:
    body = b"checkpoint bytes"
    arguments = _write(CHECKPOINT, "checkpoint", body)

    written = chain.client.put_object(**arguments)
    head = chain.client.head_object(Bucket=BUCKET, Key=CHECKPOINT, ExpectedBucketOwner="1" * 12)

    stored = chain.s3.current(CHECKPOINT)
    assert stored is not None and stored.body == body
    assert (written["ETag"], written["VersionId"]) == (stored.etag, stored.version_id)
    assert written["ChecksumSHA256"] == _checksum(body)
    assert written["ServerSideEncryption"] == "AES256"
    assert head["Metadata"] == arguments["Metadata"]
    assert (head["ContentLength"], head["ContentType"]) == (len(body), "application/x-tar")
    assert (head["VersionId"], head["ServerSideEncryption"]) == (stored.version_id, "AES256")
    # Without checksum mode S3 does not return the checksum, nor does boto3.
    assert "ChecksumSHA256" not in head
    assert chain.signer.batches == [["put_object"], ["head_object"]]


def test_s3s_refusals_read_as_the_uploader_reads_boto3s(chain: Chain) -> None:
    chain.client.put_object(**_write(CHECKPOINT, "checkpoint", b"first"))

    with pytest.raises(S3ArchiveError) as replaced:
        chain.client.put_object(**_write(CHECKPOINT, "checkpoint", b"second"))
    with pytest.raises(S3ArchiveError) as missing:
        chain.client.head_object(Bucket=BUCKET, Key=INITIAL)

    assert replaced.value.response["Error"]["Code"] == "PreconditionFailed"
    assert replaced.value.response["ResponseMetadata"]["HTTPStatusCode"] == 412
    assert _is_precondition_failure(replaced.value)
    assert not is_sandbox_archive_conditional_conflict(replaced.value)
    # A HEAD's error has no body: boto3 names it by its status.
    assert missing.value.response == {
        "Error": {"Code": "404", "Message": "Not Found"},
        "ResponseMetadata": {"HTTPStatusCode": 404},
    }
    assert _is_not_found(missing.value)
    assert chain.s3.current(CHECKPOINT).body == b"first"


def test_a_refusal_on_the_way_to_s3_never_reads_as_s3s_answer(chain: Chain) -> None:
    chain.store.holds = False
    with pytest.raises(ArchiveSigningError) as refused:
        chain.client.put_object(**_write(FINAL, "final", b"stop"))
    chain.store.holds = True
    chain.store.policy = replace(POLICY, bucket="moved-bucket", revision=5)
    with pytest.raises(ArchiveSigningError) as moved:
        chain.client.put_object(**_write(FINAL, "final", b"stop"))

    assert (refused.value.status, refused.value.error_type) == (403, "archive_request_refused")
    # 409 is also the status of S3's write conflict, which the uploader retries.
    assert (moved.value.status, moved.value.error_type) == (409, "archive_policy_changed")
    for error in (refused.value, moved.value):
        assert not hasattr(error, "response")
        assert not is_sandbox_archive_conditional_conflict(error)
        assert not _is_not_found(error)
        assert not _is_precondition_failure(error)
    assert chain.s3.served == []


def test_a_multipart_upload_is_signed_a_window_of_parts_at_a_time(
    chain: Chain, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(presigned, "SIGNING_WINDOW", 2)
    chunks = [b"abcd", b"efgh", b"ij"]

    upload_id, parts = chain.multipart(CHECKPOINT, "checkpoint", chunks)
    done = chain.client.complete_multipart_upload(
        Bucket=BUCKET,
        Key=CHECKPOINT,
        UploadId=upload_id,
        MultipartUpload={"Parts": parts},
        IfNoneMatch="*",
    )

    stored = chain.s3.current(CHECKPOINT)
    assert stored is not None and stored.body == b"abcdefghij"
    assert (done["ETag"], done["VersionId"]) == (stored.etag, stored.version_id)
    assert done["ChecksumSHA256"].endswith("-3")
    assert chain.signer.batches == [
        ["create_multipart_upload"],
        ["upload_part", "upload_part"],
        ["upload_part"],
        ["complete_multipart_upload"],
    ]


def test_a_request_signed_ahead_is_signed_again_before_it_could_expire(
    chain: Chain, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(presigned, "SIGNING_WINDOW", 4)
    chunks = [b"abcd", b"efgh", b"ij"]
    whole = _write(FINAL, "final", b"".join(chunks))
    created = chain.client.create_multipart_upload(
        **{name: whole[name] for name in ("Bucket", "Key", "ContentType", "Metadata")}
    )
    calls = [
        ("upload_part", _part(created["UploadId"], FINAL, number, chunk))
        for number, chunk in enumerate(chunks, start=1)
    ]

    with chain.client.planned(calls):
        chain.client.upload_part(**calls[0][1], Body=chunks[0])
        chain.now[0] += ARCHIVE_REQUEST_EXPIRES_S - FRESH_MARGIN_S
        chain.client.upload_part(**calls[1][1], Body=chunks[1])
        chain.client.upload_part(**calls[2][1], Body=chunks[2])

    assert chain.signer.batches == [
        ["create_multipart_upload"],
        ["upload_part"] * 3,
        ["upload_part"],
        ["upload_part"],
    ]
    assert [operation for operation, _key, status in chain.s3.served if status == 200] == [
        "create_multipart_upload",
        "upload_part",
        "upload_part",
        "upload_part",
    ]


def test_a_ranged_read_gets_one_exact_version_a_window_at_a_time(
    chain: Chain, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(presigned, "SIGNING_WINDOW", 3)
    original = b"0123456789"
    written = chain.client.put_object(**_write(CHECKPOINT, "checkpoint", original))
    # A later version under the same key, written behind the archive's back.
    later = replace(chain.s3.current(CHECKPOINT), body=b"XXXXXXXXXX", version_id="version-99")
    chain.s3.versions[CHECKPOINT].append(later)
    ranges = ["bytes=0-3", "bytes=4-7", "bytes=8-9"]
    calls = [
        (
            "get_object",
            {"Bucket": BUCKET, "Key": CHECKPOINT, "VersionId": written["VersionId"], "Range": r},
        )
        for r in ranges
    ]

    with chain.client.planned(calls):
        pieces = [chain.client.get_object(**call) for _action, call in calls]
    first = pieces[0]["Body"]
    read = [first.read(3), first.read(3), first.read(3)]
    first.close()
    rest = [piece["Body"].read() for piece in pieces[1:]]

    assert read == [b"012", b"3", b""]
    assert b"".join([b"0123", *rest]) == original
    assert [piece["ContentRange"] for piece in pieces] == [
        "bytes 0-3/10",
        "bytes 4-7/10",
        "bytes 8-9/10",
    ]
    assert [piece["ContentLength"] for piece in pieces] == [4, 4, 2]
    assert {piece["VersionId"] for piece in pieces} == {written["VersionId"]}
    assert chain.signer.batches == [["put_object"], ["get_object"] * 3]
    assert chain.store.asked[-1] == f"restoring_checkpoint runner-a {written['VersionId']}"


def test_one_snapshot_version_is_deleted(chain: Chain) -> None:
    written = chain.client.put_object(**_write(SNAPSHOT, "checkpoint", b"installed"))

    chain.client.delete_object(Bucket=BUCKET, Key=SNAPSHOT, VersionId=written["VersionId"])

    assert chain.s3.current(SNAPSHOT) is None
    assert chain.store.asked == [
        "building_snapshot runner-a " + "d" * 32,
        f"deleting_snapshot runner-a {'d' * 32} {written['VersionId']}",
    ]


def test_an_error_inside_a_completions_200_is_tried_once_more(chain: Chain) -> None:
    upload_id, parts = chain.multipart(FINAL, "final", [b"abcd", b"ef"])
    chain.s3.complete_error = "InternalError"
    complete = {
        "Bucket": BUCKET,
        "Key": FINAL,
        "UploadId": upload_id,
        "MultipartUpload": {"Parts": parts},
    }

    done = chain.client.complete_multipart_upload(**complete)

    assert done["VersionId"] == chain.s3.current(FINAL).version_id
    completions = [entry for entry in chain.s3.served if entry[0] == "complete_multipart_upload"]
    assert len(completions) == 2
    # Both tries were signed once: the URL is still fresh.
    assert chain.signer.batches[-1] == ["complete_multipart_upload"]
    assert chain.signer.batches.count(["complete_multipart_upload"]) == 1


def test_an_error_inside_every_200_reads_as_s3s_server_error(chain: Chain) -> None:
    upload_id, parts = chain.multipart(FINAL, "final", [b"abcd", b"ef"])

    def failing(request: httpx.Request) -> httpx.Response:
        chain.s3.complete_error = "SlowDown"
        return chain.s3.handle(request)

    client = chain.with_transport(failing)
    with pytest.raises(S3ArchiveError) as failed:
        client.complete_multipart_upload(
            Bucket=BUCKET, Key=FINAL, UploadId=upload_id, MultipartUpload={"Parts": parts}
        )

    assert failed.value.response["Error"]["Code"] == "SlowDown"
    assert failed.value.response["ResponseMetadata"]["HTTPStatusCode"] == 500
    assert chain.s3.current(FINAL) is None


def test_s3_is_tried_once_more_after_a_dropped_connection(chain: Chain) -> None:
    dropped: list[str] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        if not dropped:
            dropped.append(request.method)
            raise httpx.ConnectError("connection reset")
        return chain.s3.handle(request)

    with pytest.raises(S3ArchiveError) as missing:
        chain.with_transport(flaky).head_object(Bucket=BUCKET, Key=CHECKPOINT)

    assert _is_not_found(missing.value)
    assert dropped == ["HEAD"]
    assert chain.signer.batches == [["head_object"]]


def test_s3_out_of_reach_is_reported_without_the_signed_url(chain: Chain) -> None:
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot connect to {request.url}")

    with pytest.raises(S3ArchiveUnreachable) as failed:
        chain.with_transport(unreachable).head_object(Bucket=BUCKET, Key=CHECKPOINT)

    assert "Signature" not in str(failed.value)
    assert "https://" not in str(failed.value)
    assert failed.value.__cause__ is None
    assert not hasattr(failed.value, "response")


def test_the_request_log_names_no_signed_url(
    chain: Chain, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    # HTTPX logs each request's URL at INFO, the level a host logs at. Its
    # logger starts as a fresh process has it, set up as the sandbox manager's
    # entrypoint sets it up.
    monkeypatch.setattr(logging.getLogger("httpx"), "filters", [])
    configure_process_logging()
    caplog.set_level(logging.INFO, logger="httpx")
    sent: list[httpx.URL] = []

    def recorded(request: httpx.Request) -> httpx.Response:
        sent.append(request.url)
        return chain.s3.handle(request)

    chain.with_transport(recorded).put_object(**_write(CHECKPOINT, "checkpoint", b"bytes"))

    [url] = sent
    signature = url.params["X-Amz-Signature"]
    assert signature
    assert signature not in caplog.text
    logged = [record.getMessage() for record in caplog.records if record.name == "httpx"]
    assert any(
        line.startswith(f"HTTP Request: PUT {url.copy_with(query=None)} ") for line in logged
    )


def test_a_redirect_is_s3s_refusal_and_is_not_followed(chain: Chain) -> None:
    chain.store.policy = replace(POLICY, region="eu-west-1", revision=5)

    with pytest.raises(S3ArchiveError) as moved:
        chain.client.put_object(**_write(CHECKPOINT, "checkpoint", b"bytes"))

    assert moved.value.response["Error"]["Code"] == "PermanentRedirect"
    assert moved.value.response["ResponseMetadata"]["HTTPStatusCode"] == 301
    assert [code for code, _message in chain.s3.refused] == ["PermanentRedirect"]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"ACL": "public-read"}, TypeError),
        ({"IfNoneMatch": '"an-etag"'}, TypeError),
        ({"ChecksumAlgorithm": "CRC32"}, TypeError),
        ({"Body": bytearray(b"bytes")}, TypeError),
        ({"Body": b"longer than signed"}, ValueError),
    ],
)
def test_what_a_signed_request_cannot_carry_is_refused_before_signing(
    chain: Chain, change: dict[str, Any], error: type[Exception]
) -> None:
    arguments = {**_write(CHECKPOINT, "checkpoint", b"bytes"), **change}

    with pytest.raises(error):
        chain.client.put_object(**arguments)

    assert chain.signer.batches == []


class FixedSigner:
    """A signer that answers every operation with the same request."""

    def __init__(self, request: SignedArchiveRequest) -> None:
        self.request = request

    def sign(self, bucket: str, operations: Any) -> list[SignedArchiveRequest]:
        return [self.request for _operation in operations]

    def close(self) -> None:
        pass


@pytest.mark.parametrize(
    "request_",
    [
        SignedArchiveRequest("PUT", "https://archive-bucket.s3.amazonaws.com/k", {}, 300),
        SignedArchiveRequest("HEAD", "http://archive-bucket.s3.amazonaws.com/k", {}, 300),
    ],
)
def test_a_request_signed_for_another_method_or_in_the_clear_is_not_sent(
    request_: SignedArchiveRequest,
) -> None:
    sent: list[httpx.Request] = []
    client = PresignedS3ArchiveClient(
        FixedSigner(request_), transport=httpx.MockTransport(sent.append)
    )

    with pytest.raises(ArchiveSigningError):
        client.head_object(Bucket=BUCKET, Key=CHECKPOINT)

    assert sent == []


def test_a_stream_that_breaks_off_is_out_of_reach_not_a_short_object() -> None:
    def broken() -> Any:
        yield b"0123"
        raise httpx.ReadError("connection reset")

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Length": "10"}, content=broken())

    url = "https://archive-bucket.s3.us-west-2.amazonaws.com/k"
    client = PresignedS3ArchiveClient(
        FixedSigner(SignedArchiveRequest("GET", url, {}, 300)),
        transport=httpx.MockTransport(answer),
    )
    body = client.get_object(Bucket=BUCKET, Key=CHECKPOINT)["Body"]

    assert body.read(4) == b"0123"
    with pytest.raises(S3ArchiveUnreachable):
        body.read(4)
    body.close()


def _relay_signer(handler: Any) -> RelayArchiveSigner:
    return RelayArchiveSigner(
        token=MANAGER_TOKEN, client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def test_the_relay_signer_sends_the_managers_token_and_reads_the_answer() -> None:
    seen: list[httpx.Request] = []

    def relay(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        signed = {"method": "HEAD", "url": "https://b/k", "headers": {"a": "b"}, "expires_in": 300}
        return httpx.Response(200, json={"requests": [signed]})

    signed = _relay_signer(relay).sign(BUCKET, [{"action": "head_object", "key": "k"}])

    assert signed == [SignedArchiveRequest("HEAD", "https://b/k", {"a": "b"}, 300)]
    assert seen[0].url == ARCHIVE_RELAY_URL
    assert seen[0].headers[presigned.MANAGER_TOKEN_HEADER] == MANAGER_TOKEN
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, json={"requests": []}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(
            200,
            json={
                "requests": [
                    {"method": "HEAD", "url": "https://b/k", "headers": {}, "expires_in": 3600}
                ]
            },
        ),
        httpx.Response(
            200,
            json={
                "requests": [
                    {"method": "HEAD", "url": "https://b/k", "headers": [], "expires_in": 60}
                ]
            },
        ),
    ],
)
def test_the_relay_signer_refuses_an_answer_it_cannot_trust(answer: httpx.Response) -> None:
    with pytest.raises(ArchiveSigningError) as refused:
        _relay_signer(lambda _request: answer).sign(BUCKET, [{"action": "head_object", "key": "k"}])

    assert refused.value.status is None


def test_the_relay_signer_reports_the_refusal_it_was_given() -> None:
    envelope = {"detail": {"error": {"type": "host_not_enrolled", "message": "no credential yet"}}}

    with pytest.raises(ArchiveSigningError) as refused:
        _relay_signer(lambda _request: httpx.Response(503, json=envelope)).sign(
            BUCKET, [{"action": "head_object", "key": "k"}]
        )

    assert (refused.value.status, refused.value.error_type) == (503, "host_not_enrolled")
    assert "no credential yet" in str(refused.value)


def test_the_relay_signer_tries_a_dropped_connection_once_more() -> None:
    tries: list[int] = []

    def relay(_request: httpx.Request) -> httpx.Response:
        tries.append(1)
        raise httpx.RemoteProtocolError("server disconnected")

    with pytest.raises(ArchiveSigningError) as unreachable:
        _relay_signer(relay).sign(BUCKET, [{"action": "head_object", "key": "k"}])

    assert len(tries) == 2
    assert unreachable.value.status is None
    assert "could not be reached" in str(unreachable.value)


def test_a_stale_object_version_stays_readable_only_by_its_own_id(chain: Chain) -> None:
    written = chain.client.put_object(**_write(CHECKPOINT, "checkpoint", b"kept"))
    chain.s3.versions[CHECKPOINT].append(
        StoredObject(b"", "version-77", "", "", {}, None, {}, delete_marker=True)
    )

    pinned = chain.client.get_object(Bucket=BUCKET, Key=CHECKPOINT, VersionId=written["VersionId"])
    with pytest.raises(S3ArchiveError) as current:
        chain.client.get_object(Bucket=BUCKET, Key=CHECKPOINT)

    assert pinned["Body"].read() == b"kept"
    assert current.value.response["Error"]["Code"] == "NoSuchKey"
    assert _is_not_found(current.value)
