"""A deletion's archive, from its host to S3 in parts, and the container's removal after it.

The host's service, its routes, the control plane's client, store and worker are
the real ones, with small parts. :class:`tests.support.fake_s3.FakeS3` answers
both sides as S3 does. Only Docker and the ledger row are stand-ins.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import tarfile
import threading
import time
from collections import namedtuple
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from botocore.exceptions import ClientError
from tests.support.archive_policy import hooked_supervisor
from tests.support.fake_s3 import (
    ACCESS_KEY_ID,
    SECRET_ACCESS_KEY,
    FakeS3,
    StoredObject,
    serve_sdk,
)
from tests.support.process_backend import ProcessBackend

from cloud_agent.domain.sandbox_deletion import (
    DELETION_RETRY_MAX_ATTEMPTS,
    DELETION_RETRY_WINDOW_SECONDS,
    DeletionFailure,
    DeletionFailureDecision,
    decide_deletion_failure,
)
from cloud_agent.sandbox_archive.sandbox_archive import (
    ArchiveParts,
    S3SandboxArchiveStore,
    SandboxArchiveConfiguration,
    SandboxArchiveMissing,
    SandboxArchiveVerificationError,
    regional_s3_client,
)
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent.workers import sandbox_deletion as worker
from cloud_agent_host.archive.deletion_upload import archive_checksums, send_parts
from cloud_agent_host.archive.sandbox_archive_presigned import SignedArchiveRequest
from cloud_agent_host.archive.sandbox_archives import SCRATCH_DISK_RESERVE_BYTES
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxSpec,
    ChatSandboxStatus,
)
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.sandbox_manager import _shut_down, create_app
from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_host.supervisor import sandbox_deletion_backup as deletion_backup
from cloud_agent_host.supervisor.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_deletion import (
    DELETE_ARCHIVED,
    PREPARE_ARCHIVE,
    READ_SANDBOX,
    SEND_ARCHIVE,
    AbortedDeletion,
    AbsentSandbox,
    ArchivedDeletion,
    DiscardedSandbox,
    PreparedArchive,
    SandboxArchiveUploadRequest,
    SentParts,
    StoredPart,
)
from cloud_agent_shared.sandbox_archive_settings import GIB, SandboxArchivePolicy

PART_BYTES = 1024
CONTAINER_ID = "container-1"
KEY = "cloud-agent/sandbox/deletion/sandbox-1/delete-1/archive.tar"
POLICY = SandboxArchivePolicy(
    enabled=True,
    bucket="archive-bucket",
    region="us-west-2",
    aws_access_key_id=ACCESS_KEY_ID,
    aws_secret_access_key=SECRET_ACCESS_KEY,
)
CONFIGURATION = SandboxArchiveConfiguration.from_policy(POLICY)

_DiskUsage = namedtuple("_DiskUsage", "total used free")


class _Docker:
    """One stopped container, whose export is larger than a single PUT may be."""

    def __init__(self, spec):
        self.backend = SimpleNamespace(uid=10001, gid=10001, image="image", runtime="runc")
        self.current = ChatSandboxInspection(
            container_id=CONTAINER_ID,
            name=spec.container_name,
            status=ChatSandboxStatus.STOPPED,
            running=False,
            image="image",
            labels=spec.docker_labels(),
            mounts=(),
            networks=(),
        )
        self.exports = 0
        self.removed_after: list[str] = []
        self.ledger: _Ledger | None = None
        self.own_bytes = self.whole_bytes = 0
        #: Runs after the export's bytes are written, and before its last check.
        self.exported = lambda: None

    def require_existing(self, spec, *, container_id):
        if self.current is None or container_id != CONTAINER_ID:
            raise SessionLeaseLost("container identity changed")
        return self.current

    require_stopped_archive = require_existing

    def inspect(self, name):
        named = self.current is not None and name in (self.current.container_id, self.current.name)
        return self.current if named else None

    def export_stopped_archive(self, spec, *, container_id, output, max_bytes, check):
        self.require_existing(spec, container_id=container_id)
        if self.own_bytes > max_bytes:
            raise ArchiveExportTooLarge("sandbox archive exceeds the size limit")
        check(self.whole_bytes)
        self.exports += 1
        with tarfile.open(fileobj=output, mode="w") as bundle:
            info = tarfile.TarInfo("workspace/file.bin")
            payload = b"".join(hashlib.sha256(b"%d" % index).digest() for index in range(200))
            info.size = len(payload)
            bundle.addfile(info, io.BytesIO(payload))
        output.flush()
        self.exported()
        check(0)
        return {"Id": container_id}

    def remove_stopped_archived(self, spec, *, container_id):
        self.require_existing(spec, container_id=container_id)
        assert self.ledger is not None
        self.removed_after.append(self.ledger.state)
        self.current = None


class _Ledger:
    """One sandbox's deletion columns, as the store keeps them."""

    def __init__(self):
        self.state = "pending"
        self.archive: dict = {}
        self.failures: list[dict] = []
        self.owned = True
        self.renewals = 0
        self.attempts = 0
        self.requested_at = datetime.now(UTC)
        #: Automatic retries stopped until an administrator resumes the request.
        self.stopped = False
        self.cleanup_key: str | None = None
        #: The administrator gave up the archive.
        self.discard = False
        self.recover_reclaimed_admin_sandbox_discard = AsyncMock(return_value=False)
        self.update_admin_sandbox_deletion_attempt_stage = AsyncMock()

    def resume(self):
        """What an administrator's Resume deletion does."""
        self.stopped, self.attempts = False, 0

    async def claim_due_admin_sandbox_deletion(self, *, ttl_seconds, packing=None):
        if self.stopped or self.state not in {"pending", "archived"}:
            return None
        self.attempts += 1
        return {
            "id": "sandbox-1",
            "origin_thread_id": "thread-origin",
            "host": "host-one",
            "generation": 2,
            "container_id": CONTAINER_ID,
            "deletion_request_id": "delete-1",
            "deletion_claim_token": "claim-token",
            "deletion_state": self.state,
            "deletion_discard": self.discard,
            "deletion_archive_key": self.archive.get("archive_key"),
            "deletion_sha256": self.archive.get("sha256"),
            "deletion_composite_sha256": self.archive.get("composite_sha256"),
            "deletion_size_bytes": self.archive.get("size_bytes"),
            "deletion_attempt_number": self.attempts,
            "deletion_retry_count": self.attempts,
            "deletion_retry_started_at": self.requested_at,
            "deletion_cleanup_required": self.cleanup_key is not None,
            "deletion_cleanup_archive_key": self.cleanup_key,
        }

    async def record_admin_sandbox_archive(self, **values):
        self.state, self.archive = "archived", values
        return True

    async def complete_admin_sandbox_deletion(self, **_values):
        self.state = "deleted"
        return True

    async def complete_admin_sandbox_discard(self, **_values):
        assert self.discard
        self.state = "deleted"
        return True

    async def renew_admin_sandbox_deletion_claim(
        self, *, for_cleanup=False, cleanup_archive_key=None, **_values
    ):
        self.renewals += 1
        if self.owned and for_cleanup:
            self.cleanup_key = cleanup_archive_key
        return self.owned

    async def fail_admin_sandbox_deletion(self, **values):
        self.failures.append(values)
        decision = decide_deletion_failure(
            DeletionFailure(
                deletion_state=self.state,
                retry_count=self.attempts,
                window_open=True,
                retain_pending=values["retain_pending"],
                retry_class=values["retry_class"],
                error=values["error"],
            )
        )
        self.stopped = decision.retry_stopped
        if not (decision.retry_scheduled or decision.retry_stopped):
            self.state = "failed"
        return DeletionFailureDecision(
            recorded=True,
            retry_scheduled=decision.retry_scheduled,
            retry_at=None,
            terminal_reason=decision.terminal_reason,
        )


class _Killed(BaseException):
    """The control plane's process ends here."""


class Deletion:
    """One sandbox's deletion across the control plane, its host and S3."""

    def __init__(self, tmp_path, monkeypatch):
        self.monkeypatch = monkeypatch
        self.state_dir = tmp_path
        self.spec = ChatSandboxSpec(
            thread_id="thread-origin",
            sandbox_id="sandbox-1",
            generation=2,
            runtime_id="claude-code",
        )
        self.docker = _Docker(self.spec)
        self.ledger = self.docker.ledger = _Ledger()
        self.bucket = FakeS3(
            bucket="archive-bucket",
            region="us-west-2",
            min_part_bytes=PART_BYTES,
            max_put_bytes=4 * PART_BYTES,
        )
        sdk = regional_s3_client(CONFIGURATION)
        serve_sdk(self.bucket, sdk)
        self.archives = S3SandboxArchiveStore(CONFIGURATION, client=sdk)
        #: Sees each part's request before S3 does, one at a time, and may answer it instead.
        self.on_part = None
        self._s3_lock = threading.Lock()
        #: Part numbers S3 got, in order.
        self.sent: list[int] = []
        #: Host routes whose next answer is lost, after the host did what it asks.
        self.lost_answers: list[str] = []
        #: Fields of a host route's answers that arrive changed.
        self.changed_answers: dict[str, dict] = {}
        self.restart_host()
        monkeypatch.setattr(worker, "PARTS_PER_CALL", 3)
        monkeypatch.setattr(worker, "RETRY_PAUSES_SECONDS", (0, 0, 0))
        monkeypatch.setattr(
            worker.S3SandboxArchiveStore, "for_deployment", AsyncMock(return_value=self.archives)
        )
        monkeypatch.setattr(worker, "sandbox_manager_for_host", lambda _host: self.client)
        # The disk of the machine that runs the tests may be nearly full.
        _free(monkeypatch, 500 * GIB)

    def restart_host(self, *, told=True):
        """Start the host's sandbox manager over what an earlier one left on disk.

        Its runner has not told it of the sandbox yet without ``told``.
        """
        supervisor = hooked_supervisor(self.docker)
        if self.docker.current is not None and told:
            member = SharedMemberManifest(
                thread_id="thread-origin", native_session_id="native", resident_slot_id=0
            )
            supervisor.register_manifest(self.spec, [member], expected_container_id=CONTAINER_ID)
        self.service = SandboxDeletionBackupService(
            supervisor, state_dir=self.state_dir, s3_transport=httpx.MockTransport(self._s3)
        )
        self.service._part_bytes = PART_BYTES
        self.app = create_app(
            token="host-secret", backend=ProcessBackend(), shared_session_supervisor=supervisor
        )
        self.app.state.context.deletion_backup = self.service
        self.app_transport = httpx.ASGITransport(app=self.app)
        self.client = SandboxManagerClient(
            "http://host",
            "host-secret",
            client=httpx.AsyncClient(transport=httpx.MockTransport(self._host)),
        )

    def _s3(self, request):
        number = int(request.url.params["partNumber"])
        with self._s3_lock:
            self.sent.append(number)
            answer = self.on_part(number, request) if self.on_part is not None else None
            return answer or self.bucket.handle(request)

    async def _host(self, request):
        answer = await self.app_transport.handle_async_request(request)
        route = request.url.path.rpartition("/")[2]
        if route in self.changed_answers:
            await answer.aread()
            return httpx.Response(200, json={**answer.json(), **self.changed_answers[route]})
        if route in self.lost_answers:
            self.lost_answers.remove(route)
            raise httpx.ReadError("connection reset")
        return answer

    async def attempt(self):
        store = SimpleNamespace(
            sandbox=self.ledger,
            host_pool=SimpleNamespace(get_host=AsyncMock(return_value={"host": "host-one"})),
        )
        return await worker.delete_one_archived_sandbox(store)

    @property
    def directory(self):
        return self.state_dir / hashlib.sha256(b"delete-1").hexdigest()

    @property
    def identity(self):
        return ArchiveIdentity("thread-origin", "delete-1", 2, CONTAINER_ID, KEY)

    def check_deleted(self):
        """The container went only after S3's own checksum of the whole object was recorded."""
        assert self.ledger.state == "deleted"
        assert self.docker.current is None
        assert self.docker.removed_after == ["archived"]
        [stored] = self.bucket.versions[KEY]
        assert len(stored.body) == self.ledger.archive["size_bytes"]
        assert hashlib.sha256(stored.body).hexdigest() == self.ledger.archive["sha256"]
        assert stored.checksum_sha256 == self.ledger.archive["composite_sha256"]
        with tarfile.open(fileobj=io.BytesIO(stored.body)) as bundle:
            manifest = json.load(bundle.extractfile("manifest.json"))
            rootfs = bundle.extractfile("container-rootfs.tar").read()
        assert manifest["rootfs_sha256"] == hashlib.sha256(rootfs).hexdigest()
        assert self.bucket.uploads == {}

    def check_kept(self):
        """The container and its files stay, and no archive was recorded."""
        assert self.docker.current is not None
        assert self.docker.removed_after == []
        assert self.ledger.archive == {}
        assert self.bucket.uploads == {}


async def _send_parts(deletion, archive, upload_id, signed):
    """What the host answers when the control plane has it send some parts."""
    upload = SandboxArchiveUploadRequest(
        request_id="delete-1",
        generation=2,
        expected_container_id=CONTAINER_ID,
        archive_key=KEY,
        sha256=archive.sha256,
        size_bytes=archive.size_bytes,
        upload_id=upload_id,
        parts=signed,
    )
    return await deletion.client.send(SEND_ARCHIVE, upload, thread_id="thread-origin")


@pytest.fixture
def deletion(tmp_path, monkeypatch):
    return Deletion(tmp_path, monkeypatch)


async def test_a_sandbox_too_large_for_one_put_is_archived_in_parts_and_deleted(deletion):
    assert await deletion.attempt()
    deletion.check_deleted()
    [stored] = deletion.bucket.versions[KEY]
    assert len(stored.body) > deletion.bucket.max_put_bytes
    assert sorted(deletion.sent) == list(range(1, len(stored.body) // PART_BYTES + 1))
    assert deletion.ledger.failures == []
    assert deletion.docker.exports == 1
    assert not list(deletion.directory.glob("*.tar"))


async def test_a_part_damaged_on_the_way_is_refused_by_s3_and_sent_again(deletion):
    damaged = []

    def damage(number, request):
        if number != 5 or damaged:
            return None
        damaged.append(number)
        body = b"X" + request.content[1:]
        return deletion.bucket.handle(
            httpx.Request("PUT", request.url, headers=request.headers, content=body)
        )

    deletion.on_part = damage
    assert await deletion.attempt()
    assert [code for code, _message in deletion.bucket.refused if code == "BadDigest"]
    assert deletion.sent.count(5) == 2
    deletion.check_deleted()


async def test_a_file_that_changed_on_the_hosts_disk_never_becomes_an_archive(deletion):
    deletion.service.prepare(deletion.identity)
    rootfs = deletion.directory / "container-rootfs.tar"
    content = bytearray(rootfs.read_bytes())
    content[5 * PART_BYTES] ^= 1
    rootfs.write_bytes(content)
    assert await deletion.attempt()
    deletion.check_kept()
    assert deletion.bucket.versions == {}
    assert deletion.ledger.state == "failed"
    [failure] = deletion.ledger.failures
    assert (failure["sandbox_manager_status"], failure["retry_class"]) == (409, "operator_action")
    # Its container is free again, and its request ended.
    assert (deletion.directory / "abort.json").exists()


async def test_requests_that_expire_during_the_upload_are_signed_again(deletion):
    expired = []

    def expire(number, _request):
        if 4 <= number <= 6 and number not in expired:
            expired.append(number)
            deletion.bucket.clock = lambda: time.time() + 301
        else:
            deletion.bucket.clock = time.time

    deletion.on_part = expire
    assert await deletion.attempt()
    assert "Request has expired" in [message for _code, message in deletion.bucket.refused]
    deletion.check_deleted()


def test_no_part_is_begun_when_its_request_is_about_to_expire():
    _whole, checksums = archive_checksums([b"x" * 3000], PART_BYTES)
    assert (
        send_parts(
            [b"x" * 3000],
            {1: SimpleNamespace(expires_in=300)},  # type: ignore[dict-item]
            checksums,
            3000,
            deadline=time.monotonic() - 1,
            stopped=lambda: False,
        )
        == {}
    )


@pytest.mark.parametrize("appears", ["before the upload", "during it"])
async def test_an_object_already_at_the_key_is_never_replaced(deletion, appears):
    other = StoredObject(b"other", "version-0", '"etag"', "text/plain", {}, None, {})

    def write(_number=0, _request=None):
        deletion.bucket.versions[KEY] = [other]

    if appears == "during it":
        deletion.on_part = write
    else:
        write()
    assert await deletion.attempt()
    assert deletion.bucket.versions[KEY] == [other]
    refused = [code for code, _message in deletion.bucket.refused]
    assert ("PreconditionFailed" in refused) is (appears == "during it")
    assert (deletion.sent == []) is (appears == "before the upload")
    deletion.check_kept()
    # Another object stays there, so no attempt can follow.
    assert deletion.ledger.state == "failed"
    [failure] = deletion.ledger.failures
    assert failure["failure_code"] == "archive_verification_failed"


@pytest.mark.parametrize("wrong", ["etag", "checksum", "part missing", "part added", "size"])
async def test_a_part_list_unlike_what_s3_stored_creates_no_object(deletion, wrong):
    receipt = deletion.service.prepare(deletion.identity)
    archive = ArchiveParts.from_receipt(receipt)
    count = len(archive.part_sha256s)
    upload_id = await deletion.archives.start_upload(KEY)
    signed = await deletion.archives.sign_parts(KEY, upload_id, archive, list(range(1, count + 1)))
    sent = await _send_parts(deletion, archive, upload_id, signed)
    etags = {part.number: part.etag for part in sent.parts}
    sums = archive.part_sha256s
    if wrong == "etag":
        etags[2] = etags[3]
    elif wrong == "checksum":
        archive = replace(archive, part_sha256s=(sums[1], sums[0], *sums[2:]))
    elif wrong == "part missing":
        archive = replace(archive, part_sha256s=sums[:-1])
    elif wrong == "part added":
        archive = replace(archive, part_sha256s=(*sums, sums[0]))
        etags[count + 1] = etags[1]
    else:
        archive = replace(archive, size_bytes=archive.size_bytes - 1)

    with pytest.raises(SandboxArchiveVerificationError):
        await deletion.archives.complete_upload(KEY, upload_id, archive, etags)

    assert deletion.bucket.versions == {}
    assert deletion.bucket.uploads == {}
    with pytest.raises(SandboxArchiveMissing):
        await deletion.archives.verify_archive(
            KEY, archive.sha256, archive.size_bytes, archive.composite_sha256
        )


async def test_the_stand_in_refuses_a_gap_in_the_part_numbers_as_s3_does(deletion):
    """S3 assembles such parts, except under a composite checksum."""
    sdk = regional_s3_client(CONFIGURATION)
    serve_sdk(deletion.bucket, sdk)
    upload = {"Bucket": "archive-bucket", "Key": KEY}
    upload["UploadId"] = sdk.create_multipart_upload(**upload, ChecksumAlgorithm="SHA256")[
        "UploadId"
    ]
    part = {"PartNumber": 2, "ChecksumSHA256": base64.b64encode(b"s" * 32).decode()}
    deletion.bucket.uploads[upload["UploadId"]].parts[2] = (b"x", "e", part["ChecksumSHA256"])
    with pytest.raises(ClientError) as refused:
        sdk.complete_multipart_upload(**upload, MultipartUpload={"Parts": [{**part, "ETag": "e"}]})
    assert refused.value.response["ResponseMetadata"]["HTTPStatusCode"] == 500


async def test_an_archive_recorded_after_a_single_put_still_verifies(deletion):
    """Its row has no checksum over parts; S3 answers the SHA-256 of the whole object."""
    body = b"an archive of an earlier release"
    digest = hashlib.sha256(body)
    checksum = base64.b64encode(digest.digest()).decode()
    deletion.bucket.versions[KEY] = [
        StoredObject(body, "version-0", '"etag"', "text/plain", {}, checksum, {})
    ]
    uri = f"s3://archive-bucket/{KEY}"
    receipt = await deletion.archives.verify_archive(uri, digest.hexdigest(), len(body), None)
    assert (receipt.archive_uri, receipt.version_id) == (uri, "version-0")
    with pytest.raises(SandboxArchiveVerificationError):
        await deletion.archives.verify_archive(uri, "0" * 64, len(body), None)


def _once_after(owner, name, raised, monkeypatch, *, asks=None, before=False):
    """Have the control plane end once, as soon as ``owner.name`` has answered.

    ``asks`` is the call to the host after which it ends, where ``name`` sends them all.
    """
    call = getattr(owner, name)
    pending = [raised]

    async def answer(*args, **kwargs):
        if asks is not None and args[0] is not asks:
            return await call(*args, **kwargs)
        if before and pending:
            raise pending.pop()
        result = await call(*args, **kwargs)
        if pending:
            raise pending.pop()
        return result

    monkeypatch.setattr(owner, name, answer)


@pytest.mark.parametrize("host_restarts", [False, True])
@pytest.mark.parametrize("ending", ["killed", "stopped"])
@pytest.mark.parametrize(
    "step", ["prepared", "some parts", "all parts", "completed", "recorded", "removed"]
)
async def test_a_deletion_goes_on_after_the_control_plane_ended_at_any_step(
    deletion, monkeypatch, step, ending, host_restarts
):
    raised = _Killed() if ending == "killed" else asyncio.CancelledError()
    owner, name, asks = {
        "prepared": (deletion.client, "send", PREPARE_ARCHIVE),
        "some parts": (deletion.client, "send", SEND_ARCHIVE),
        "all parts": (deletion.archives, "complete_upload", None),
        "completed": (deletion.archives, "complete_upload", None),
        "recorded": (deletion.ledger, "record_admin_sandbox_archive", None),
        "removed": (deletion.client, "send", DELETE_ARCHIVED),
    }[step]
    _once_after(owner, name, raised, monkeypatch, asks=asks, before=step == "all parts")
    with monkeypatch.context() as patch, pytest.raises(type(raised)):
        if ending == "killed":
            # A killed process cleans nothing up; the next attempt drops its upload.
            patch.setattr(worker, "_record_failure", AsyncMock())
            patch.setattr(deletion.archives, "abort_upload", AsyncMock())
        await deletion.attempt()
    assert deletion.bucket.uploads == {} or ending == "killed"
    assert (deletion.docker.current is None) is (step == "removed")
    deletion.sent.clear()
    if host_restarts:
        deletion.restart_host()

    assert await deletion.attempt()

    deletion.check_deleted()
    assert deletion.docker.exports == 1
    assert (deletion.sent == []) is (step in {"completed", "recorded", "removed"})
    assert [failure["retain_pending"] for failure in deletion.ledger.failures] == (
        [True] if ending == "stopped" else []
    )


@pytest.mark.parametrize("route", ["prepare", "upload", "commit"])
async def test_a_host_answer_that_is_lost_is_asked_for_again(deletion, route):
    deletion.lost_answers = [route]
    assert await deletion.attempt()
    if route == "commit":
        # The archive is recorded by then: the next attempt removes the container, or finds
        # it removed.
        assert deletion.ledger.state == "archived"
        assert await deletion.attempt()
    deletion.check_deleted()
    assert deletion.docker.exports == 1


async def test_a_host_that_restarts_while_it_packs_packs_again(deletion):
    first = deletion.docker.exported

    def restart():
        deletion.docker.exported = first
        raise OSError("the sandbox manager was killed")

    deletion.docker.exported = restart
    deletion.monkeypatch.setattr(worker, "RETRY_PAUSES_SECONDS", (0,))
    app = deletion.app_transport

    async def die(request):
        if not request.url.path.endswith("/prepare"):
            return await app.handle_async_request(request)
        with pytest.raises(OSError, match="was killed"):
            await app.handle_async_request(request)
        deletion.restart_host()
        raise httpx.ReadError("connection reset")

    deletion.app_transport = SimpleNamespace(handle_async_request=die)
    assert await deletion.attempt()
    deletion.check_deleted()
    assert deletion.docker.exports == 2


# -- what one failure leaves for the next attempt ---------------------------------------


async def test_a_conflict_at_the_completion_is_tried_again_with_the_same_packed_archive(
    deletion, caplog
):
    deletion.bucket.complete_conflicts = 1
    assert await deletion.attempt()
    deletion.check_kept()
    [failure] = deletion.ledger.failures
    assert (failure["retry_class"], failure["retain_pending"]) == ("transient", True)
    assert failure["cleanup_outcome"] == "not_required"
    assert await deletion.attempt()
    deletion.check_deleted()
    assert deletion.docker.exports == 1
    # The second attempt aborts the first one's upload again, which is no failure to report.
    logged = [record.getMessage() for record in caplog.records]
    assert "Sandbox archive upload was not completed" in logged
    assert "Sandbox archive upload was not aborted" not in logged


def _failing(deletion, operation, status, *, times=1):
    """Have S3 answer ``status`` to the control plane's next calls of ``operation``."""
    client = deletion.archives._client
    call = getattr(client, operation)
    left = [times]

    def answer(**request):
        if left[0] and (operation != "head_object" or KEY in deletion.bucket.versions):
            left[0] -= 1
            raise ClientError(
                {"Error": {"Code": str(status)}, "ResponseMetadata": {"HTTPStatusCode": status}},
                operation,
            )
        return call(**request)

    deletion.monkeypatch.setattr(client, operation, answer)


@pytest.mark.parametrize("status", [500, 403])
async def test_a_failed_look_at_the_stored_object_sends_no_part_again(deletion, status):
    _failing(deletion, "head_object", status)
    assert await deletion.attempt()
    assert deletion.docker.current is not None
    assert deletion.ledger.failures[0]["retry_class"] == "transient"
    deletion.sent.clear()
    assert await deletion.attempt()
    deletion.check_deleted()
    assert deletion.sent == []


@pytest.mark.parametrize("operation", ["create_multipart_upload", "complete_multipart_upload"])
async def test_an_upload_s3_keeps_failing_ends_with_the_retries_and_frees_the_host(
    deletion, operation
):
    _failing(deletion, operation, 503, times=100)
    for attempt in range(1, DELETION_RETRY_MAX_ATTEMPTS + 1):
        assert deletion.ledger.state == "pending"
        assert await deletion.attempt()
        # The host keeps the archive for as long as another attempt follows.
        kept = (deletion.directory / "container-rootfs.tar").exists()
        assert kept is (attempt < DELETION_RETRY_MAX_ATTEMPTS)
    deletion.check_kept()
    assert deletion.docker.exports == 1
    assert deletion.ledger.state == "failed"
    assert deletion.ledger.failures[-1]["cleanup_outcome"] == "acknowledged"
    # Its slot and its container are free: an administrator can ask again.
    again = replace(deletion.identity, request_id="delete-2")
    assert deletion.service.prepare(again)["size_bytes"] > 0


async def test_the_last_attempt_is_also_the_one_the_retry_window_leaves_no_time_after(deletion):
    deletion.bucket.complete_conflicts = 1
    deletion.ledger.requested_at -= timedelta(seconds=DELETION_RETRY_WINDOW_SECONDS - 30)
    assert await deletion.attempt()
    deletion.check_kept()
    assert deletion.ledger.state == "failed"
    assert (deletion.directory / "abort.json").exists()


@pytest.mark.parametrize("packed", [False, True])
async def test_a_host_that_stays_away_leaves_a_request_that_can_be_resumed(deletion, packed):
    if packed:
        deletion.bucket.complete_conflicts = 1
        assert await deletion.attempt()

    async def away(_request):
        raise httpx.ConnectError("connection refused")

    deletion.app_transport, online = (
        SimpleNamespace(handle_async_request=away),
        (deletion.app_transport),
    )
    while await deletion.attempt():
        pass
    assert deletion.ledger.attempts == DELETION_RETRY_MAX_ATTEMPTS
    assert (deletion.ledger.state, deletion.ledger.stopped) == ("pending", True)
    deletion.app_transport = online
    deletion.ledger.resume()
    assert await deletion.attempt()
    deletion.check_deleted()
    assert deletion.docker.exports == 1


@pytest.mark.parametrize("last", ["/thread-origin", "/prepare", "/upload"])
async def test_a_host_lost_in_the_last_attempt_keeps_its_archive_for_the_resumption(deletion, last):
    deletion.bucket.complete_conflicts = DELETION_RETRY_MAX_ATTEMPTS - 1
    for _ in range(DELETION_RETRY_MAX_ATTEMPTS - 1):
        assert await deletion.attempt()
    online, gone = deletion.app_transport, []

    async def drops(request):
        if gone or request.url.path.endswith(last):
            gone.append(request.url.path)
            raise httpx.ConnectError("connection refused")
        return await online.handle_async_request(request)

    deletion.app_transport = SimpleNamespace(handle_async_request=drops)
    assert await deletion.attempt()
    assert (deletion.ledger.state, deletion.ledger.stopped) == ("pending", True)
    assert not any(path.endswith("abort") for path in gone)
    deletion.app_transport = online
    deletion.ledger.resume()
    assert await deletion.attempt()
    deletion.check_deleted()
    assert deletion.docker.exports == 1


@pytest.mark.parametrize("available", [True, False])
async def test_a_discard_takes_over_a_request_whose_archive_is_not_stored(deletion, available):
    """What the host packed and sent goes, and then the container, with no archive stored."""
    client = deletion.archives._client
    abort, dropped = client.abort_multipart_upload, []

    def abort_with_a_part_on_its_way(**request):
        upload = deletion.bucket.uploads.get(request["UploadId"])
        answer = abort(**request)
        if not dropped:
            deletion.bucket.uploads[request["UploadId"]] = upload
        dropped.append((request["Key"], request["UploadId"]))
        return answer

    deletion.monkeypatch.setattr(client, "abort_multipart_upload", abort_with_a_part_on_its_way)
    deletion.bucket.complete_conflicts = 1
    assert await deletion.attempt()
    assert (deletion.directory / "container-rootfs.tar").exists()
    deletion.ledger.discard = True
    if not available:
        deletion.monkeypatch.setattr(
            worker.S3SandboxArchiveStore,
            "for_deployment",
            AsyncMock(return_value=S3SandboxArchiveStore(SandboxArchiveConfiguration())),
        )
    assert await deletion.attempt()
    assert (deletion.ledger.state, deletion.docker.current) == ("deleted", None)
    assert (deletion.ledger.archive, deletion.bucket.versions) == ({}, {})
    assert not (deletion.directory / "container-rootfs.tar").exists()
    assert len(dropped) == (2 if available else 1)
    assert len(set(dropped)) == 1
    assert (deletion.bucket.uploads == {}) is available


async def test_archives_disabled_after_the_packing_free_the_host(deletion):
    deletion.bucket.complete_conflicts = 1
    assert await deletion.attempt()
    enabled = worker.S3SandboxArchiveStore.for_deployment
    enabled.return_value = S3SandboxArchiveStore(SandboxArchiveConfiguration())
    assert await deletion.attempt()
    deletion.check_kept()
    assert deletion.ledger.state == "failed"
    assert (deletion.directory / "abort.json").exists()


async def test_parts_that_reach_s3_after_the_abort_are_dropped_too(deletion):
    """S3 may store a part that was on its way when its upload was aborted."""
    client = deletion.archives._client
    abort = client.abort_multipart_upload
    late = set()

    def abort_with_a_part_on_its_way(**request):
        upload = deletion.bucket.uploads.get(request["UploadId"])
        answer = abort(**request)
        if request["UploadId"] not in late:
            late.add(request["UploadId"])
            deletion.bucket.uploads[request["UploadId"]] = upload
        return answer

    deletion.monkeypatch.setattr(client, "abort_multipart_upload", abort_with_a_part_on_its_way)
    deletion.bucket.complete_conflicts = 2
    assert await deletion.attempt()
    first = set(deletion.bucket.uploads)
    assert first
    # The next attempt drops the last one's upload, and the end of the request its own.
    deletion.ledger.attempts = DELETION_RETRY_MAX_ATTEMPTS - 1
    assert await deletion.attempt()
    assert len(late) == 2
    deletion.check_kept()
    assert deletion.ledger.state == "failed"


@pytest.mark.parametrize("completes", ["first", "second"])
async def test_two_workers_on_one_request_leave_an_archive_the_host_accepts(deletion, completes):
    """One lost its claim and does not know it yet, so both have the host send parts in turn."""
    archive = ArchiveParts.from_receipt(deletion.service.prepare(deletion.identity))
    numbers = list(range(1, len(archive.part_sha256s) + 1))
    half = len(numbers) // 2
    uploads = {name: await deletion.archives.start_upload(KEY) for name in ("first", "second")}
    etags = {}

    async def send(name, chosen):
        upload_id = uploads[name]
        signed = await deletion.archives.sign_parts(KEY, upload_id, archive, chosen)
        answer = await _send_parts(deletion, archive, upload_id, signed)
        if name == completes:
            etags.update({part.number: part.etag for part in answer.parts})

    for name, chosen in (
        ("first", numbers[:half]),
        ("second", numbers[:half]),
        ("first", numbers[half:]),
        ("second", numbers[half:]) if completes == "second" else ("second", numbers[:1]),
    ):
        await send(name, chosen)
    await deletion.archives.complete_upload(KEY, uploads[completes], archive, etags)
    assert await deletion.attempt()
    deletion.check_deleted()
    assert deletion.ledger.failures == []


# -- the host's manager ends ------------------------------------------------------------


@pytest.mark.parametrize("phase", ["pack", "upload"])
async def test_a_manager_that_ends_and_stays_away_is_waited_for_without_an_administrator(
    deletion, phase
):
    """Its shutdown waits for neither an export nor an upload, which can take hours."""
    context = deletion.app.state.context
    reached = threading.Event()

    def until_the_manager_ends(*_args):
        reached.set()
        assert deletion.service._ending.wait(10)

    if phase == "pack":
        deletion.docker.exported = until_the_manager_ends
    else:
        deletion.on_part = until_the_manager_ends
    cut = asyncio.Event()
    running = deletion.app_transport

    async def cut_off(request):
        """As uvicorn does with the requests that are open when the manager ends."""
        answer = asyncio.ensure_future(running.handle_async_request(request))
        await asyncio.wait(
            {answer, asyncio.ensure_future(cut.wait())}, return_when="FIRST_COMPLETED"
        )
        if cut.is_set():
            answer.cancel()
            raise httpx.RemoteProtocolError("Server disconnected")
        return await answer

    async def away(_request):
        raise httpx.ConnectError("connection refused")

    deletion.app_transport = SimpleNamespace(handle_async_request=cut_off)
    attempt = asyncio.create_task(deletion.attempt())
    assert await asyncio.to_thread(reached.wait, 10)
    cut.set()
    deletion.app_transport = SimpleNamespace(handle_async_request=away)
    started = time.monotonic()
    await _shut_down(
        context, archive_started=False, terminals_started=False, resource_collector=None
    )
    assert time.monotonic() - started < 3
    assert await asyncio.wait_for(attempt, timeout=10)
    assert not (deletion.directory / "abort.json").exists()
    assert (deletion.directory / "container-rootfs.tar").exists() is (phase == "upload")
    # The next two attempts find no manager, and one that knows no sandbox yet.
    assert await deletion.attempt()
    deletion.restart_host(told=False)
    assert await deletion.attempt()
    assert [failure["retry_class"] for failure in deletion.ledger.failures] == ["transient"] * 3
    assert deletion.ledger.state == "pending"
    deletion.docker.exported = lambda: None
    deletion.on_part = None
    deletion.restart_host()
    assert await deletion.attempt()
    deletion.check_deleted()
    assert deletion.docker.exports == (2 if phase == "pack" else 1)


# -- what the control plane checks of a host's answers ----------------------------------


@pytest.mark.parametrize("then", ["delete", "abort", "discard"])
async def test_a_receipt_has_only_fields_that_the_contract_names(deletion, then):
    """The host leaves out what the type of the answer does not have."""
    sent_as = {
        "prepare": PreparedArchive,
        "upload": SentParts,
        "commit": ArchivedDeletion,
        "abort": AbortedDeletion,
        "discard": DiscardedSandbox,
        "discard_absent": AbsentSandbox,
    }
    archive = ArchiveParts.from_receipt(deletion.service.prepare(deletion.identity))
    upload_id = await deletion.archives.start_upload(KEY)
    numbers = list(range(1, len(archive.part_sha256s) + 1))
    # Nobody completes the upload, so the receipts name it.
    signed = await deletion.archives.sign_parts(KEY, upload_id, archive, numbers)
    named = {"sha256": archive.sha256, "size_bytes": archive.size_bytes}
    receipts = {
        "upload": deletion.service.upload(
            deletion.identity,
            **named,
            upload_id=upload_id,
            parts={part.pop("number"): SignedArchiveRequest("PUT", **part) for part in signed},
        ),
        "prepare": deletion.service.prepare(deletion.identity),
    }
    if then == "delete":
        receipts["commit"] = deletion.service.commit(deletion.identity, **named)
    elif then == "abort":
        receipts["abort"] = deletion.service.abort(deletion.identity)
    else:
        without = replace(deletion.identity, archive_key="")
        receipts["discard"] = deletion.service.discard(without, sandbox_id="sandbox-1")
        receipts["discard_absent"] = deletion.service.discard_absent(
            "delete-2", thread_id="thread-origin", sandbox_id="sandbox-1", generation=2
        )

    assert {step: set(receipt) for step, receipt in receipts.items()} == {
        step: set(sent_as[step].model_fields) for step in receipts
    }
    for part in receipts["upload"]["parts"]:
        assert set(part) == set(StoredPart.model_fields)


@pytest.mark.parametrize("route", ["prepare", "upload"])
@pytest.mark.parametrize("field", ["request_id", "container_id", "archive_key"])
async def test_an_answer_for_another_request_or_container_completes_nothing(deletion, route, field):
    deletion.changed_answers[route] = {field: "another"}
    assert await deletion.attempt()
    deletion.check_kept()
    assert deletion.bucket.versions == {}
    assert (deletion.sent == []) is (route == "prepare")
    [failure] = deletion.ledger.failures
    assert failure["retry_class"] == "operator_action"


@pytest.mark.parametrize("changed", [{"sha256": "0" * 64}, {"size_bytes": 1}])
async def test_an_upload_answer_for_other_bytes_completes_nothing(deletion, changed):
    deletion.changed_answers["upload"] = changed
    assert await deletion.attempt()
    deletion.check_kept()
    assert deletion.bucket.versions == {}


@pytest.mark.parametrize("held_by", ["delete-1", "another"])
async def test_a_sandbox_held_for_another_request_is_not_archived(deletion, held_by):
    """The host holds it for this one too, from an earlier attempt, and answers it busy."""
    deletion.service.prepare(replace(deletion.identity, request_id=held_by))
    status = await deletion.client.send(READ_SANDBOX, NoFields(), thread_id="thread-origin")
    assert (status.group_busy, status.archive_request_id) == (True, held_by)
    assert await deletion.attempt()
    if held_by == "delete-1":
        deletion.check_deleted()
    else:
        deletion.check_kept()
        [failure] = deletion.ledger.failures
        assert failure["failure_code"] == "stop_verification_rejected"


async def test_a_claim_is_renewed_while_the_host_packs_and_a_lost_one_ends_the_upload(
    deletion, monkeypatch
):
    monkeypatch.setattr(worker, "CLAIM_RENEWAL_SECONDS", 0.01)
    send = deletion.client.send

    async def slow(call, *args, **kwargs):
        if call is PREPARE_ARCHIVE:
            while deletion.ledger.renewals < 3:
                await asyncio.sleep(0.01)
        if call is SEND_ARCHIVE:
            deletion.ledger.owned = False
            await asyncio.Event().wait()
        return await send(call, *args, **kwargs)

    monkeypatch.setattr(deletion.client, "send", slow)
    assert await asyncio.wait_for(deletion.attempt(), timeout=10)
    deletion.check_kept()
    # Another worker has the request, so this one leaves the host's archive alone.
    assert not (deletion.directory / "abort.json").exists()
    assert deletion.ledger.state == "pending"
    deletion.ledger.owned = True
    monkeypatch.undo()


def _free(monkeypatch, free):
    monkeypatch.setattr(
        deletion_backup.shutil, "disk_usage", lambda _path: _DiskUsage(2 * free, free, free)
    )


async def test_a_host_without_room_for_the_archive_refuses_before_it_exports(deletion, monkeypatch):
    deletion.docker.whole_bytes = 50_000
    _free(monkeypatch, SCRATCH_DISK_RESERVE_BYTES + 49_999)
    assert await deletion.attempt()
    deletion.check_kept()
    assert deletion.docker.exports == 0
    [failure] = deletion.ledger.failures
    assert "too little free disk space" in failure["error"]
    # Nothing was packed, so the administrator can ask for either deletion at once.
    assert (failure["sandbox_manager_status"], failure["retry_class"]) == (507, "operator_action")
    assert (deletion.ledger.state, failure["cleanup_outcome"]) == ("failed", "acknowledged")


async def test_a_host_with_just_enough_room_packs_the_archive(deletion, monkeypatch):
    deletion.docker.whole_bytes = 50_000
    _free(monkeypatch, SCRATCH_DISK_RESERVE_BYTES + 50_000)
    assert await deletion.attempt()
    deletion.check_deleted()


async def test_a_sandbox_over_the_limit_is_refused_with_the_limit_in_the_error(deletion):
    deletion.docker.own_bytes = 100 * 1024**3 + 1
    assert await deletion.attempt()
    deletion.check_kept()
    [failure] = deletion.ledger.failures
    assert "larger than an archive may be (100 GiB)" in failure["error"]
    assert (failure["sandbox_manager_status"], failure["retry_class"]) == (413, "operator_action")
