"""Sandbox archives stored and read back as a host stores them, end to end.

The uploader makes its S3 calls through the client the sandbox manager gives
it, :class:`PresignedS3ArchiveClient`, which holds no S3 credential. Each call
is signed by the control plane's own route, asked through the archive relay as
on a host, and sent to :class:`tests.support.fake_s3.FakeS3`, which checks
every signature, signed header and expiry as S3 does and enforces conditions,
checksums and versions. So these tests cover what a host's archives meet: a
conditional write and its retry, an upload in parts signed a window at a time,
a ranged download pinned to one version, a snapshot's deletion, and the writes
the control plane refuses before anything reaches S3.
"""

from __future__ import annotations

import hashlib
import io
import tempfile
from base64 import b64encode
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.archive_requests import (
    POLICY,
    ArchiveHostStore,
    CountingSigner,
    StubVersioning,
    relayed_signer,
)
from tests.support.fake_s3 import FakeS3, S3Refusal

from cloud_agent_host.archive import (
    sandbox_archive_presigned as presigned,
    sandbox_archive_ranges,
    sandbox_archive_s3,
)
from cloud_agent_host.archive.running_retry import CheckpointAbandoned, RunningRetry
from cloud_agent_host.archive.sandbox_archive_presigned import (
    ArchiveSigningError,
    PresignedS3ArchiveClient,
    S3ArchiveError,
    S3ArchiveUnreachable,
    archive_fault_passes,
)
from cloud_agent_host.archive.sandbox_archive_s3 import (
    S3_CONNECT_TIMEOUT_S,
    S3_READ_TIMEOUT_S,
    SandboxArchiveAlreadyExists,
    SandboxArchiveDownloadError,
    SandboxArchiveReceipt,
    SandboxArchiveS3Uploader,
    SandboxArchiveUploadError,
    archive_destination,
)
from cloud_agent_shared.environment_snapshots import owner_hash
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key
from cloud_agent_shared.sandbox_archive_settings import MIB, MIN_MULTIPART_PART_BYTES

if TYPE_CHECKING:
    from collections.abc import Iterator

NAMESPACE = "host-namespace"
SANDBOX = "asbx_one"
OWNER = owner_hash("user-1")
SNAPSHOT_ID = "d" * 32
#: Anything over 8 KiB is uploaded in parts, of S3's smallest size.
PARTED = replace(
    POLICY, multipart_threshold_bytes=8 * 1024, multipart_part_bytes=MIN_MULTIPART_PART_BYTES
)


@dataclass
class Archive:
    uploader: SandboxArchiveS3Uploader
    signer: CountingSigner
    s3: FakeS3
    store: ArchiveHostStore
    versioning: StubVersioning
    #: The transport bounds each S3 request was sent with.
    timeouts: list[dict[str, Any]]


@pytest.fixture
def archive(monkeypatch: pytest.MonkeyPatch) -> Iterator[Archive]:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "unit-test-control-secret")
    from cloud_agent.tokens import mint_host_token

    credential = mint_host_token(host="runner-a")
    store = ArchiveHostStore(credential)
    store.policy = PARTED
    versioning = StubVersioning()
    s3 = FakeS3(bucket=PARTED.bucket, region=PARTED.region)
    timeouts: list[dict[str, Any]] = []

    def send(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        return s3.handle(request)

    with relayed_signer(store, versioning, credential) as signer:
        client = PresignedS3ArchiveClient(signer, transport=httpx.MockTransport(send))
        uploader = SandboxArchiveS3Uploader(archive_destination(PARTED), client=client)
        yield Archive(uploader, signer, s3, store, versioning, timeouts)
        uploader.close()
        client.close()


def _upload(archive: Archive, phase: str, body: bytes) -> SandboxArchiveReceipt:
    return archive.uploader.upload(
        namespace=NAMESPACE,
        sandbox_id=SANDBOX,
        generation=1,
        phase=phase,  # type: ignore[arg-type]
        body=io.BytesIO(body),
        size=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
    )


def _initial_exists(archive: Archive, body: bytes) -> bool:
    return archive.uploader.initial_exists(
        namespace=NAMESPACE,
        sandbox_id=SANDBOX,
        generation=1,
        size=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
    )


def test_an_initial_archive_is_written_once_and_a_lost_answer_is_found_again(
    archive: Archive,
) -> None:
    body = b"initial bundle"

    missing = _initial_exists(archive, body)
    receipt = _upload(archive, "initial", body)
    with pytest.raises(SandboxArchiveAlreadyExists):
        _upload(archive, "initial", body)
    found = _initial_exists(archive, body)
    with pytest.raises(SandboxArchiveUploadError, match="does not match"):
        _upload(archive, "initial", b"another bundle")

    stored = archive.s3.current(receipt.key)
    assert stored is not None and stored.body == body
    assert len(archive.s3.versions[receipt.key]) == 1
    assert receipt.version_id == stored.version_id
    assert stored.checksum_sha256 == b64encode(hashlib.sha256(body).digest()).decode()
    assert (missing, found) == (False, True)
    # Both retries met S3's own condition; the stored object's metadata told them apart.
    assert [code for code, _message in archive.s3.refused] == [
        "NoSuchKey",
        "PreconditionFailed",
        "PreconditionFailed",
    ]
    assert archive.signer.batches == [
        ["head_object"],
        ["put_object"],
        ["put_object"],
        ["head_object"],
        ["head_object"],
        ["put_object"],
        ["head_object"],
    ]
    # Every S3 request has the bounds the SDK client had.
    bounds = {
        "connect": float(S3_CONNECT_TIMEOUT_S),
        "read": float(S3_READ_TIMEOUT_S),
        "write": float(S3_READ_TIMEOUT_S),
        "pool": float(S3_READ_TIMEOUT_S),
    }
    assert archive.timeouts == [bounds] * len(archive.signer.batches)


def test_a_large_archive_goes_in_parts_signed_a_window_at_a_time(
    archive: Archive, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(presigned, "SIGNING_WINDOW", 2)
    body = bytes(range(256)) * (11 * MIB // 256)

    receipt = _upload(archive, "initial", body)

    stored = archive.s3.current(receipt.key)
    assert stored is not None and stored.body == body
    assert receipt.version_id == stored.version_id
    assert stored.checksum_sha256 is not None and stored.checksum_sha256.endswith("-3")
    assert archive.s3.uploads == {}
    # Parts of 5, 5 and 1 MiB and the completion were named before the first
    # part was read, so they were signed two at a time, in whatever order the
    # part workers asked.
    assert archive.signer.batches[0] == ["create_multipart_upload"]
    assert sorted(sorted(batch) for batch in archive.signer.batches[1:]) == [
        ["complete_multipart_upload", "upload_part"],
        ["upload_part", "upload_part"],
    ]


@pytest.mark.parametrize("stored", ["this checkpoint", "another object", "nothing", "unlisted"])
def test_a_checkpoint_whose_completion_went_unanswered_is_compared_with_the_object(
    archive: Archive, monkeypatch: pytest.MonkeyPatch, stored: str
) -> None:
    """S3 no longer has the upload the repeated completion names; the object tells what became."""
    body = bytes(range(256)) * (MIN_MULTIPART_PART_BYTES // 256 + 1)
    key = checkpoint_object_key(sandbox_id=SANDBOX, generation=1, checkpoint_id=SNAPSHOT_ID)
    handle = archive.s3.handle
    unanswered: list[str] = []

    def lose_the_answer(request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or b"uploadId" not in request.url.query or unanswered:
            return handle(request)
        unanswered.append(key)
        if stored in ("nothing", "unlisted"):
            archive.s3.uploads.clear()
            archive.s3.may_list = stored != "unlisted"
        else:
            handle(request)
            if stored == "another object":
                archive.s3.versions[key][-1].metadata["archive-sha256"] = "0" * 64
        raise httpx.ReadTimeout("no answer", request=request)

    monkeypatch.setattr(archive.s3, "handle", lose_the_answer)

    def upload() -> SandboxArchiveReceipt:
        return archive.uploader.upload_checkpoint(
            sandbox_id=SANDBOX,
            generation=1,
            checkpoint_id=SNAPSHOT_ID,
            body=io.BytesIO(body),
            size=len(body),
            sha256=hashlib.sha256(body).hexdigest(),
            deadline=None,
        )

    if stored == "this checkpoint":
        receipt = upload()
        (version,) = archive.s3.versions[key]
        assert (receipt.key, receipt.size, receipt.version_id) == (
            key,
            len(body),
            version.version_id,
        )
    elif stored == "another object":
        with pytest.raises(SandboxArchiveUploadError, match="does not match"):
            upload()
    else:
        with pytest.raises(S3ArchiveError) as refused:
            upload()
        assert refused.value.code == "NoSuchUpload"
        assert archive_fault_passes(refused.value)
    assert unanswered == [key]


@pytest.mark.parametrize("moment", ["between parts", "within a part", "before the completion"])
def test_an_abandoned_retry_ends_its_multipart_upload(
    archive: Archive, monkeypatch: pytest.MonkeyPatch, moment: str
) -> None:
    monkeypatch.setattr(sandbox_archive_s3, "_PART_UPLOAD_WORKERS", 1)
    body = bytes(range(256)) * (3 * MIN_MULTIPART_PART_BYTES // 256)
    key = checkpoint_object_key(sandbox_id=SANDBOX, generation=1, checkpoint_id=SNAPSHOT_ID)
    retry = RunningRetry()
    uploader = archive.uploader.giving_way(retry)
    handle = archive.s3.handle
    parts: list[int] = []

    def abandon_at_its_moment(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            parts.append(len(request.content))
            if len(parts) == (3 if moment == "before the completion" else 1):
                retry.abandon()
        return handle(request)

    if moment == "within a part":
        pieces = presigned.PresignedS3ArchiveClient._pieces

        def broken_off(client: PresignedS3ArchiveClient, chunk: bytes) -> Iterator[bytes]:
            for piece in pieces(client, chunk):
                yield piece
                retry.abandon()

        monkeypatch.setattr(PresignedS3ArchiveClient, "_pieces", broken_off)
    monkeypatch.setattr(archive.s3, "handle", abandon_at_its_moment)

    with pytest.raises((CheckpointAbandoned, S3ArchiveUnreachable)):
        uploader.upload_checkpoint(
            sandbox_id=SANDBOX,
            generation=1,
            checkpoint_id=SNAPSHOT_ID,
            body=io.BytesIO(body),
            size=len(body),
            sha256=hashlib.sha256(body).hexdigest(),
            deadline=None,
        )

    assert (
        len(parts) == {"between parts": 1, "within a part": 0, "before the completion": 3}[moment]
    )
    assert archive.s3.uploads == {}
    assert archive.s3.served[-1][0] == "abort_multipart_upload"
    assert archive.s3.versions.get(key) is None
    # Every other upload goes on.
    assert _upload(archive, "final", body).size == len(body)


def test_a_checkpoint_is_read_back_from_its_own_version_in_ranges(
    archive: Archive, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox_archive_ranges, "RANGE_BYTES", 2048)
    monkeypatch.setattr(sandbox_archive_s3, "RANGED_DOWNLOAD_MIN_BYTES", 4096)
    body = bytes(range(256)) * 20
    digest = hashlib.sha256(body).hexdigest()
    receipt = archive.uploader.upload_checkpoint(
        sandbox_id=SANDBOX,
        generation=1,
        checkpoint_id="c" * 32,
        body=io.BytesIO(body),
        size=len(body),
        sha256=digest,
    )
    # A later version under the same key, written behind the archive's back.
    written = archive.s3.current(receipt.key)
    assert written is not None
    archive.s3.versions[receipt.key].append(
        replace(written, body=b"X" * len(body), version_id="version-99")
    )

    with tempfile.TemporaryFile() as output:
        archive.uploader.download_checkpoint(
            sandbox_id=SANDBOX,
            key=receipt.key,
            version_id=receipt.version_id,
            size=len(body),
            sha256=digest,
            output=output,
        )
        output.seek(0)
        read = output.read()

    assert read == body
    assert [
        status for operation, _key, status in archive.s3.served if operation == "get_object"
    ] == [206, 206, 206]
    # Ranges of 2, 2 and 1 KiB, named before the first was read, signed together.
    assert archive.signer.batches == [["put_object"], ["get_object"] * 3]
    assert archive.store.asked[-1] == f"restoring_checkpoint runner-a {receipt.version_id}"


@pytest.mark.parametrize("ranges", [False, True], ids=["one stream", "ranges"])
@pytest.mark.parametrize(
    ("gone", "code", "invalid"),
    [
        ("marked deleted", None, False),
        ("version deleted", "NoSuchVersion", True),
        ("everything deleted", "NoSuchVersion", True),
        ("answered", "NoSuchKey", True),
        ("answered", "NoSuchBucket", False),
        ("answered", "AccessDenied", False),
    ],
)
def test_only_a_checkpoint_object_that_is_gone_is_called_that(
    archive: Archive,
    monkeypatch: pytest.MonkeyPatch,
    ranges: bool,
    gone: str,
    code: str | None,
    invalid: bool,
) -> None:
    """Every read names a version, so a delete marker over it changes nothing."""
    if ranges:
        monkeypatch.setattr(sandbox_archive_ranges, "RANGE_BYTES", 2048)
        monkeypatch.setattr(sandbox_archive_s3, "RANGED_DOWNLOAD_MIN_BYTES", 4096)
    body = bytes(range(256)) * 20
    digest = hashlib.sha256(body).hexdigest()
    receipt = archive.uploader.upload_checkpoint(
        sandbox_id=SANDBOX,
        generation=1,
        checkpoint_id="c" * 32,
        body=io.BytesIO(body),
        size=len(body),
        sha256=digest,
    )
    versions = archive.s3.versions[receipt.key]
    if gone == "marked deleted":
        versions.append(
            replace(versions[-1], body=b"", version_id="version-98", delete_marker=True)
        )
    elif gone == "version deleted":
        versions[:] = [replace(versions[-1], version_id="version-99")]
    elif gone == "everything deleted":
        archive.s3.versions.clear()
    else:

        def refuse(*_args: object) -> None:
            assert code is not None
            raise S3Refusal(403 if code == "AccessDenied" else 404, code)

        monkeypatch.setattr(archive.s3, "_get_object", refuse)

    def download() -> bytes:
        with tempfile.TemporaryFile() as output:
            archive.uploader.download_checkpoint(
                sandbox_id=SANDBOX,
                key=receipt.key,
                version_id=receipt.version_id,
                size=len(body),
                sha256=digest,
                output=output,
            )
            output.seek(0)
            return output.read()

    if code is None:
        assert download() == body
        return
    with pytest.raises(SandboxArchiveDownloadError if invalid else S3ArchiveError) as raised:
        download()
    cause = raised.value.__cause__ if invalid else raised.value
    assert isinstance(cause, S3ArchiveError) and cause.code == code


def test_a_snapshot_is_written_read_and_deleted_by_its_version(archive: Archive) -> None:
    body = b"installed packages"
    digest = hashlib.sha256(body).hexdigest()
    receipt = archive.uploader.upload_environment_snapshot(
        owner=OWNER, snapshot_id=SNAPSHOT_ID, body=io.BytesIO(body), size=len(body), sha256=digest
    )
    output = io.BytesIO()

    archive.uploader.download_environment_snapshot(
        owner=OWNER,
        snapshot_id=SNAPSHOT_ID,
        key=receipt.key,
        version_id=receipt.version_id,
        size=len(body),
        sha256=digest,
        output=output,
    )
    archive.uploader.delete_environment_snapshot(
        owner=OWNER, snapshot_id=SNAPSHOT_ID, key=receipt.key, version_id=receipt.version_id
    )

    assert output.getvalue() == body
    assert archive.s3.current(receipt.key) is None
    assert archive.signer.batches == [["put_object"], ["get_object"], ["delete_object"]]
    assert archive.store.asked == [
        f"building_snapshot runner-a {SNAPSHOT_ID}",
        f"usable_snapshot runner-a {SNAPSHOT_ID} {receipt.version_id}",
        f"deleting_snapshot runner-a {SNAPSHOT_ID} {receipt.version_id}",
    ]


@pytest.mark.parametrize(
    ("answer", "status", "error_type"),
    [
        ("Suspended", 409, "archive_versioning_disabled"),
        ("unreachable", 503, "archive_storage_unavailable"),
    ],
)
@pytest.mark.parametrize("size", [1, PARTED.multipart_threshold_bytes + 1], ids=["put", "parts"])
def test_without_bucket_versioning_no_archive_is_written(
    archive: Archive, answer: str, status: int, error_type: str, size: int
) -> None:
    archive.versioning.answer = answer

    with pytest.raises(ArchiveSigningError) as refused:
        _upload(archive, "final", b"x" * size)

    assert (refused.value.status, refused.value.error_type) == (status, error_type)
    assert (archive.s3.served, archive.s3.refused) == ([], [])


def test_an_archive_the_host_may_not_write_never_reaches_s3(archive: Archive) -> None:
    archive.store.holds = False
    with pytest.raises(ArchiveSigningError) as not_held:
        _upload(archive, "final", b"not this host's")
    archive.store.holds = True
    archive.store.row = None
    with pytest.raises(ArchiveSigningError) as removed:
        _upload(archive, "final", b"a removed host's")

    assert (not_held.value.status, not_held.value.error_type) == (403, "archive_request_refused")
    assert removed.value.status == 401
    assert (archive.s3.served, archive.s3.refused) == ([], [])
