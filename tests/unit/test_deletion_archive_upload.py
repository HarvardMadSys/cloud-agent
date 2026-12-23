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
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from botocore.exceptions import ClientError
from tests.support.fake_s3 import (
    ACCESS_KEY_ID,
    SECRET_ACCESS_KEY,
    FakeS3,
    StoredObject,
    serve_sdk,
)

from cloud_agent.ports.sandbox import DeletionFailureDecision
from cloud_agent.sandbox_archive.sandbox_archive import (
    ArchiveParts,
    S3SandboxArchiveStore,
    SandboxArchiveConfiguration,
    SandboxArchiveVerificationError,
    regional_s3_client,
)
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent.workers import sandbox_deletion as worker
from cloud_agent_host.archive import sandbox_deletion_backup as deletion_backup
from cloud_agent_host.archive.deletion_upload import archive_checksums, send_parts
from cloud_agent_host.archive.sandbox_archives import SCRATCH_DISK_RESERVE_BYTES
from cloud_agent_host.archive.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxSpec,
    ChatSandboxStatus,
)
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.sandbox import ProcessBackend
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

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
        self.recover_reclaimed_admin_sandbox_discard = AsyncMock(return_value=False)
        self.update_admin_sandbox_deletion_attempt_stage = AsyncMock()

    async def claim_due_admin_sandbox_deletion(self, *, ttl_seconds):
        if self.state not in {"pending", "archived"}:
            return None
        return {
            "id": "sandbox-1",
            "origin_thread_id": "thread-origin",
            "host": "host-one",
            "generation": 2,
            "container_id": CONTAINER_ID,
            "deletion_request_id": "delete-1",
            "deletion_claim_token": "claim-token",
            "deletion_state": self.state,
            "deletion_archive_key": self.archive.get("archive_key"),
            "deletion_sha256": self.archive.get("sha256"),
            "deletion_composite_sha256": self.archive.get("composite_sha256"),
            "deletion_size_bytes": self.archive.get("size_bytes"),
        }

    async def record_admin_sandbox_archive(self, **values):
        self.state, self.archive = "archived", values
        return True

    async def complete_admin_sandbox_deletion(self, **_values):
        self.state = "deleted"
        return True

    async def renew_admin_sandbox_deletion_claim(self, **_values):
        self.renewals += 1
        return self.owned

    async def fail_admin_sandbox_deletion(self, **values):
        self.failures.append(values)
        if not values["retain_pending"]:
            self.state = "failed"
        return DeletionFailureDecision(
            recorded=True,
            retry_scheduled=values["retain_pending"],
            retry_at=None,
            terminal_reason=None,
        )


class _Client(SandboxManagerClient):
    """The control plane's client, for a host whose container has always stopped."""

    async def shared_chat_sandbox_status(self, thread_id, *, timeout=60):
        return {
            "thread_id": thread_id,
            "origin_thread_id": thread_id,
            "sandbox_id": "sandbox-1",
            "generation": 2,
            "container_id": CONTAINER_ID,
            "running": False,
            "docker_status": "stopped",
            "terminal_count": 0,
            "operation_count": 0,
            "busy": False,
            "group_busy": False,
            "snapshotting": False,
        }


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
        self.restart_host()
        monkeypatch.setattr(worker, "PARTS_PER_CALL", 3)
        monkeypatch.setattr(worker, "RETRY_PAUSES_SECONDS", (0, 0, 0))
        monkeypatch.setattr(
            worker.S3SandboxArchiveStore, "for_deployment", AsyncMock(return_value=self.archives)
        )
        monkeypatch.setattr(worker, "sandbox_manager_for_host", lambda _host: self.client)

    def restart_host(self):
        """Start the host's sandbox manager over what an earlier one left on disk."""
        supervisor = SharedChatSessionSupervisor(self.docker)
        if self.docker.current is not None:
            member = SharedMemberManifest(
                thread_id="thread-origin", native_session_id="native", resident_slot_id=0
            )
            supervisor.register_manifest(self.spec, [member], expected_container_id=CONTAINER_ID)
        self.service = SandboxDeletionBackupService(
            supervisor, state_dir=self.state_dir, s3_transport=httpx.MockTransport(self._s3)
        )
        self.service._part_bytes = PART_BYTES
        app = create_app(
            token="host-secret", backend=ProcessBackend(), shared_session_supervisor=supervisor
        )
        app.state.context.deletion_backup = self.service
        self._app = httpx.ASGITransport(app=app)
        self.client = _Client(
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
        answer = await self._app.handle_async_request(request)
        route = request.url.path.rpartition("/")[2]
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
    assert deletion.ledger.failures[0]["failure_code"] == "archive_service_failed"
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


async def test_an_object_already_at_the_key_is_never_replaced(deletion):
    other = StoredObject(b"other", "version-0", '"etag"', "text/plain", {}, None, {})
    deletion.bucket.versions[KEY] = [other]
    assert await deletion.attempt()
    assert deletion.bucket.versions[KEY] == [other]
    assert "PreconditionFailed" in [code for code, _message in deletion.bucket.refused]
    deletion.check_kept()
    assert deletion.ledger.failures[0]["failure_code"] == "archive_verification_failed"


@pytest.mark.parametrize("wrong", ["etag", "checksum", "part missing", "part added", "size"])
async def test_a_part_list_unlike_what_s3_stored_creates_no_object(deletion, wrong):
    receipt = deletion.service.prepare(deletion.identity)
    archive = ArchiveParts.from_receipt(receipt)
    count = len(archive.part_sha256s)
    upload_id = await deletion.archives.start_upload(KEY)
    signed = await deletion.archives.sign_parts(KEY, upload_id, archive, list(range(1, count + 1)))
    sent = await deletion.client.upload_sandbox_deletion_archive(
        "thread-origin",
        {
            "request_id": "delete-1",
            "generation": 2,
            "expected_container_id": CONTAINER_ID,
            "archive_key": KEY,
            "sha256": archive.sha256,
            "size_bytes": archive.size_bytes,
            "upload_id": upload_id,
            "parts": signed,
        },
    )
    etags = {part["number"]: part["etag"] for part in sent["parts"]}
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

    await deletion.archives.complete_upload(KEY, upload_id, archive, etags)

    assert deletion.bucket.versions == {}
    assert deletion.bucket.uploads == {}
    with pytest.raises(SandboxArchiveVerificationError):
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


def _once_after(owner, name, raised, monkeypatch, *, before=False):
    """Have the control plane end once, as soon as ``owner.name`` has answered."""
    call = getattr(owner, name)
    pending = [raised]

    async def answer(*args, **kwargs):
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
    owner, name = {
        "prepared": (deletion.client, "prepare_sandbox_deletion"),
        "some parts": (deletion.client, "upload_sandbox_deletion_archive"),
        "all parts": (deletion.archives, "complete_upload"),
        "completed": (deletion.archives, "complete_upload"),
        "recorded": (deletion.ledger, "record_admin_sandbox_archive"),
        "removed": (deletion.client, "commit_sandbox_deletion"),
    }[step]
    _once_after(owner, name, raised, monkeypatch, before=step == "all parts")
    with monkeypatch.context() as patch, pytest.raises(type(raised)):
        if ending == "killed":
            # A killed process cleans nothing up; the lifecycle rule drops its upload.
            patch.setattr(worker, "_record_failure", AsyncMock())
            patch.setattr(deletion.archives, "abort_upload", AsyncMock())
        await deletion.attempt()
    left_over = set(deletion.bucket.uploads)
    assert left_over == set() or ending == "killed"
    assert (deletion.docker.current is None) is (step == "removed")
    deletion.sent.clear()
    if host_restarts:
        deletion.restart_host()

    assert await deletion.attempt()

    assert set(deletion.bucket.uploads) == left_over
    deletion.bucket.uploads.clear()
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
    app = deletion._app

    async def die(request):
        with pytest.raises(OSError, match="was killed"):
            await app.handle_async_request(request)
        deletion.restart_host()
        raise httpx.ReadError("connection reset")

    deletion._app = SimpleNamespace(handle_async_request=die)
    assert await deletion.attempt()
    deletion.check_deleted()
    assert deletion.docker.exports == 2


async def test_a_claim_is_renewed_while_the_host_packs_and_a_lost_one_ends_the_upload(
    deletion, monkeypatch
):
    monkeypatch.setattr(worker, "CLAIM_RENEWAL_SECONDS", 0.01)
    prepare = deletion.client.prepare_sandbox_deletion

    async def slow(*args):
        while deletion.ledger.renewals < 3:
            await asyncio.sleep(0.01)
        return await prepare(*args)

    async def never(*_args):
        deletion.ledger.owned = False
        await asyncio.Event().wait()

    monkeypatch.setattr(deletion.client, "prepare_sandbox_deletion", slow)
    monkeypatch.setattr(deletion.client, "upload_sandbox_deletion_archive", never)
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
    assert (failure["sandbox_manager_status"], failure["retry_class"]) == (507, "operator_action")
    # An administrator who freed some space asks again, with a new request.
    _free(monkeypatch, SCRATCH_DISK_RESERVE_BYTES + 50_000)
    again = replace(deletion.identity, request_id="delete-2")
    assert deletion.service.prepare(again)["size_bytes"] > 0


async def test_a_sandbox_over_the_limit_is_refused_with_the_limit_in_the_error(deletion):
    deletion.docker.own_bytes = 100 * 1024**3 + 1
    assert await deletion.attempt()
    deletion.check_kept()
    [failure] = deletion.ledger.failures
    assert "larger than an archive may be (100 GiB)" in failure["error"]
    assert (failure["sandbox_manager_status"], failure["retry_class"]) == (413, "operator_action")
