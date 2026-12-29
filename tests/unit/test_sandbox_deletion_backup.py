"""Archival integrity, admission barriers, and crash-safe deletion receipts."""

from __future__ import annotations

import base64
import errno
import hashlib
import io
import json
import os
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.process_backend import ProcessBackend

from cloud_agent_host.action_receipts import ActionReceipts
from cloud_agent_host.archive import sandbox_deletion_backup as deletion_backup
from cloud_agent_host.archive.sandbox_archive_presigned import SignedArchiveRequest
from cloud_agent_host.archive.sandbox_archives import SCRATCH_DISK_RESERVE_BYTES, ArchiveNoSpace
from cloud_agent_host.archive.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxSpec,
    ChatSandboxStatus,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.supervisor import group_lifecycle
from cloud_agent_host.supervisor.group_lifecycle import Blocker
from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest
from cloud_agent_shared.sandbox_archive_settings import GIB


class _Manager:
    def __init__(self, spec):
        self.backend = SimpleNamespace(uid=10001, gid=10001, image="image", runtime="runc")
        self.current = ChatSandboxInspection(
            container_id="container-1",
            name=spec.container_name,
            status=ChatSandboxStatus.STOPPED,
            running=False,
            image="image",
            labels=spec.docker_labels(),
            mounts=(),
            networks=(),
        )
        self.exports = 0
        self.removals = 0

    def require_existing(self, spec, *, container_id):
        assert self.current is not None
        if self.current.container_id != container_id:
            raise SessionLeaseLost("container identity changed")
        return self.current

    def require_stopped_archive(self, spec, *, container_id):
        current = self.require_existing(spec, container_id=container_id)
        if current.running:
            raise SandboxError("sandbox archive requires a stopped container")
        return current

    def inspect(self, name):
        if self.current is None:
            return None
        if name in (self.current.container_id, self.current.name):
            return self.current
        return None

    def export_stopped_archive(self, spec, *, container_id, output, max_bytes, check):
        self.require_stopped_archive(spec, container_id=container_id)
        self.exports += 1
        with tarfile.open(fileobj=output, mode="w") as bundle:
            for path, payload in {
                "workspace/repository/file.py": b"retained changes",
                "agent-state/claude/projects/native-session.json": b"native session state",
            }.items():
                info = tarfile.TarInfo(path)
                info.size = len(payload)
                bundle.addfile(info, io.BytesIO(payload))
        return {"Id": container_id, "Config": {"Image": "image", "User": "10001:10001"}}

    def remove_stopped_archived(self, spec, *, container_id):
        self.require_stopped_archive(spec, container_id=container_id)
        self.removals += 1
        self.current = None


@pytest.fixture(autouse=True)
def _roomy_disk(monkeypatch):
    """The disk of the machine that runs the tests may be nearly full."""
    monkeypatch.setattr(
        deletion_backup.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1_000 * GIB, free=500 * GIB),
    )


@pytest.fixture
def archive_setup(tmp_path):
    spec = ChatSandboxSpec(
        thread_id="thread-origin", sandbox_id="sandbox-1", generation=2, runtime_id="claude-code"
    )
    manager = _Manager(spec)
    supervisor = hooked_supervisor(manager)
    members = [
        SharedMemberManifest(
            thread_id="thread-origin", native_session_id="native-origin", resident_slot_id=0
        ),
        SharedMemberManifest(
            thread_id="thread-peer", native_session_id="native-peer", resident_slot_id=1
        ),
    ]
    supervisor.register_manifest(spec, members, expected_container_id="container-1")
    identity = ArchiveIdentity(
        "thread-origin", "delete-1", 2, "container-1", "archives/delete-1.tar"
    )
    service = SandboxDeletionBackupService(supervisor, state_dir=tmp_path)
    return manager, supervisor, service, identity, spec, members


def _signed_parts(receipt):
    """One signed request for each part, as the control plane sends them."""
    requests = {}
    for number, checksum in enumerate(receipt["part_sha256s"], start=1):
        offset = (number - 1) * receipt["part_bytes"]
        length = min(receipt["part_bytes"], receipt["size_bytes"] - offset)
        requests[number] = SignedArchiveRequest(
            method="PUT",
            url=f"https://archive.s3.amazonaws.com/object?partNumber={number}&signature=private",
            headers={"Content-Length": str(length), "x-amz-checksum-sha256": checksum},
            expires_in=300,
        )
    return requests


def _upload(
    service, identity, receipt, *, status=200, handler=None, upload_id="upload-1", parts=None
):
    calls = []

    def receive(request):
        calls.append(request)
        if handler is not None:
            return handler(request)
        return httpx.Response(status, headers={"ETag": '"etag"'} if status == 200 else {})

    service._s3_transport = httpx.MockTransport(receive)
    result = service.upload(
        identity,
        sha256=receipt["sha256"],
        size_bytes=receipt["size_bytes"],
        upload_id=upload_id,
        parts=parts or _signed_parts(receipt),
    )
    return calls, result


def test_discard_removes_stopped_container_without_export_and_replays(archive_setup):
    manager, supervisor, service, identity, spec, _members = archive_setup
    discard = replace(identity, request_id="discard-1", archive_key="")
    result = service.discard(discard, sandbox_id=spec.sandbox_id)
    assert result == {
        "request_id": "discard-1",
        "container_id": "container-1",
        "deleted": True,
    }
    assert manager.exports == 0
    assert manager.removals == 1
    assert not supervisor.owns("thread-origin")
    assert not supervisor.owns("thread-peer")
    directory = service._directory(discard)
    assert (directory / "discard.json").exists()
    assert (directory / "discarded.json").exists()
    assert not (directory / "archive.tar").exists()
    (directory / "discarded.json").unlink()
    assert service.discard(discard, sandbox_id=spec.sandbox_id)["deleted"] is True
    assert manager.removals == 1


def test_discard_refuses_a_request_whose_archive_was_committed(archive_setup):
    manager, _supervisor, service, identity, spec, _members = archive_setup
    receipt = service.prepare(identity)
    _upload(service, identity, receipt)
    service.commit(identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])
    with pytest.raises(SessionLeaseLost, match="cannot be discarded"):
        service.discard(replace(identity, archive_key=""), sandbox_id=spec.sandbox_id)
    assert manager.removals == 1


def test_an_archive_that_a_move_left_behind_is_packed_again(archive_setup):
    """The new server has the receipts of the archive that was sent, and not the archive."""
    manager, _supervisor, service, identity, _spec, _members = archive_setup
    first = service.prepare(identity)
    _upload(service, identity, first)
    service._remove_archive(service._directory(identity))
    service = _next_manager(archive_setup)

    again = service.prepare(identity)

    assert manager.exports == 2
    # The control plane drops the upload it lost sight of, and starts another.
    assert again["upload_ids"] == ["upload-1"]
    _upload(service, identity, again, upload_id="upload-2")
    done = service.commit(identity, sha256=again["sha256"], size_bytes=again["size_bytes"])
    assert done["deleted"] is True


@pytest.mark.parametrize("before", ["packed", "sent", "aborted", "restarted"])
def test_discard_takes_over_a_request_that_packed_an_archive(archive_setup, monkeypatch, before):
    """The administrator gave up the archive: it goes first, then the container."""
    manager, _supervisor, service, identity, spec, _members = archive_setup
    receipt = service.prepare(identity)
    _upload(service, identity, receipt)
    if before == "packed":
        (service._directory(identity) / "sent.json").unlink()
    elif before == "aborted":
        service.abort(identity)
    elif before == "restarted":
        service = _next_manager(archive_setup)
    remove, left = manager.remove_stopped_archived, []

    def removing(spec, **kwargs):
        left.extend(service._directory(identity).glob("*.tar"))
        remove(spec, **kwargs)

    monkeypatch.setattr(manager, "remove_stopped_archived", removing)
    discard = replace(identity, archive_key="")
    result = service.discard(discard, sandbox_id=spec.sandbox_id)
    assert result["deleted"] is True
    # The control plane drops these: S3 may hold parts of them.
    assert result.get("upload_ids", []) == ([] if before == "packed" else ["upload-1"])
    assert service.discard(discard, sandbox_id=spec.sandbox_id) == result
    assert (manager.removals, left) == (1, [])


def test_nothing_of_an_archive_goes_on_after_its_request_became_a_discard(
    archive_setup, monkeypatch
):
    """A worker that lost the request may still ask for it, and a removal may fail once."""
    manager, supervisor, service, identity, spec, _members = archive_setup
    receipt = service.prepare(identity)
    _upload(service, identity, receipt)
    remove = manager.remove_stopped_archived

    def refused(*_args, **_kwargs):
        raise SandboxError("docker did not answer")

    monkeypatch.setattr(manager, "remove_stopped_archived", refused)
    discard = replace(identity, archive_key="")
    with pytest.raises(SandboxError, match="did not answer"):
        service.discard(discard, sandbox_id=spec.sandbox_id)
    for late in (
        lambda: service.prepare(identity),
        lambda: _upload(service, identity, receipt),
        lambda: service.commit(
            identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"]
        ),
        lambda: service.abort(identity),
    ):
        with pytest.raises(SessionLeaseLost, match="aborted"):
            late()
    # Nor does it count as one of the host's packed archives, and the sandbox stays held.
    monkeypatch.setattr(deletion_backup, "MAX_PENDING_ARCHIVES", 1)
    with service._archive_slot("another"):
        group = supervisor._state.groups[spec.sandbox_id]
        assert group.life.archive_request_id == identity.request_id
    monkeypatch.setattr(manager, "remove_stopped_archived", remove)
    assert service.discard(discard, sandbox_id=spec.sandbox_id)["deleted"]
    assert (manager.exports, manager.removals) == (1, 1)


@pytest.mark.parametrize("discard", [False, True])
@pytest.mark.parametrize("remaining", ["absent", "replacement", "renamed", "unavailable"])
def test_deletion_retry_checks_absence_after_status_marks_container_lost(
    archive_setup, monkeypatch, discard, remaining
):
    manager, supervisor, service, identity, spec, _members = archive_setup
    original = manager.current
    if discard:
        identity = replace(identity, request_id="discard-1", archive_key="")

        def delete():
            return service.discard(identity, sandbox_id=spec.sandbox_id)

    else:
        receipt = service.prepare(identity)
        _upload(service, identity, receipt)

        def delete():
            return service.commit(
                identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"]
            )

    remove = manager.remove_stopped_archived

    def lost_removal_response(spec, *, container_id):
        remove(spec, container_id=container_id)
        raise SandboxError("Docker removal response was lost")

    monkeypatch.setattr(manager, "remove_stopped_archived", lost_removal_response)
    with pytest.raises(SandboxError, match="response was lost"):
        delete()
    assert manager.current is None
    with pytest.raises(SandboxError, match="container is missing"):
        supervisor.list_for_thread(identity.thread_id)

    if remaining == "replacement":
        manager.current = replace(original, container_id="replacement")
    elif remaining == "renamed":
        manager.current = replace(original, name="renamed-original")
    elif remaining == "unavailable":

        def unavailable(_container):
            raise SandboxError("Docker inspection unavailable")

        monkeypatch.setattr(manager, "inspect", unavailable)

    if remaining == "absent":
        assert delete()["deleted"] is True
        assert not supervisor.owns("thread-origin")
        assert not supervisor.owns("thread-peer")
    else:
        with pytest.raises(SandboxError):
            delete()
        assert supervisor.owns("thread-origin")
        assert supervisor.owns("thread-peer")
    assert manager.removals == 1


def test_discard_completes_stale_membership_after_proving_container_absent(
    archive_setup, monkeypatch
):
    manager, _supervisor, service, identity, spec, _members = archive_setup
    manager.current = None
    restarted = SandboxDeletionBackupService(
        hooked_supervisor(manager), state_dir=service._state_dir
    )
    discard = replace(identity, request_id="discard-absent", archive_key="")
    forgotten: list[str] = []
    monkeypatch.setattr(
        "cloud_agent_host.archive.sandbox_deletion_backup.forget_deleted_container_uploads",
        forgotten.append,
    )

    result = restarted.discard(discard, sandbox_id=spec.sandbox_id)

    assert result == {
        "request_id": "discard-absent",
        "container_id": "container-1",
        "deleted": True,
    }
    directory = restarted._directory(discard)
    assert json.loads((directory / "discard.json").read_text())["target_absent"] is True
    assert (directory / "discarded.json").exists()
    assert manager.removals == 0
    assert forgotten == [spec.container_name]
    # Replay from the authorization record after a crash before the final
    # acknowledgement; absence is proved again before completing.
    (directory / "discarded.json").unlink()
    with pytest.raises(SessionLeaseLost, match="identity changed"):
        restarted.discard(discard, sandbox_id="another-sandbox")
    assert not (directory / "discarded.json").exists()
    assert restarted.discard(discard, sandbox_id=spec.sandbox_id) == result
    assert json.loads((directory / "discarded.json").read_text())["sandbox_id"] == spec.sandbox_id
    assert forgotten == [spec.container_name, spec.container_name]


def test_absent_discard_retries_when_upload_receipt_cleanup_fails(archive_setup, monkeypatch):
    manager, _supervisor, service, identity, spec, _members = archive_setup
    manager.current = None
    restarted = SandboxDeletionBackupService(
        hooked_supervisor(manager), state_dir=service._state_dir
    )
    discard = replace(identity, request_id="discard-cleanup-retry", archive_key="")
    forgotten: list[str] = []

    def fail_once(container_name: str) -> None:
        forgotten.append(container_name)
        if len(forgotten) == 1:
            raise OSError("cleanup failed")

    monkeypatch.setattr(
        "cloud_agent_host.archive.sandbox_deletion_backup.forget_deleted_container_uploads",
        fail_once,
    )

    with pytest.raises(OSError, match="cleanup failed"):
        restarted.discard(discard, sandbox_id=spec.sandbox_id)

    directory = restarted._directory(discard)
    assert (directory / "discard.json").exists()
    assert not (directory / "discarded.json").exists()
    assert restarted.discard(discard, sandbox_id=spec.sandbox_id)["deleted"] is True
    assert forgotten == [spec.container_name, spec.container_name]


@pytest.mark.parametrize("container", ["stopped", "absent"])
def test_a_deletion_drops_the_receipts_of_the_sandboxs_actions(
    archive_setup, tmp_path, monkeypatch, container
):
    """A leftover one would keep a managed server from being released."""
    manager, _supervisor, service, identity, spec, _members = archive_setup
    monkeypatch.setenv("AGENT_HOST_CREDENTIAL_FILE", str(tmp_path / "host" / "credential"))
    receipts = ActionReceipts()
    receipts.reserve(spec.thread_id, "term_run", "bound", "deploy")
    if container == "absent":
        manager.current = None
        service = SandboxDeletionBackupService(
            hooked_supervisor(manager), state_dir=service._state_dir
        )

    service.discard(
        replace(identity, request_id="discard-1", archive_key=""), sandbox_id=spec.sandbox_id
    )

    assert list(receipts.root.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("deletion", ["none", "running", "done"])
async def test_a_terminal_closed_late_leaves_no_receipt_of_a_deleted_sandbox(
    archive_setup, tmp_path, monkeypatch, deletion
):
    """The close found the sandbox, which was then deleted before it reached the terminals."""
    manager, _supervisor, _service, identity, spec, _members = archive_setup
    monkeypatch.setenv("AGENT_HOST_CREDENTIAL_FILE", str(tmp_path / "host" / "credential"))
    spec = replace(spec, thread_id="athr_origin")
    manager.current = replace(
        manager.current, name=spec.container_name, labels=spec.docker_labels()
    )
    supervisor = hooked_supervisor(manager)
    member = SharedMemberManifest(
        thread_id=spec.thread_id, native_session_id="native-origin", resident_slot_id=0
    )
    supervisor.register_manifest(spec, [member], expected_container_id="container-1")
    service = SandboxDeletionBackupService(supervisor, state_dir=tmp_path / "deletions")
    app = create_app(
        token="host-secret", backend=ProcessBackend(), shared_session_supervisor=supervisor
    )
    context = app.state.context
    discard = replace(identity, thread_id=spec.thread_id, request_id="discard-1", archive_key="")
    run = "term_00000000-0000-4000-8000-000000000001"
    found = context.terminal_scope

    def found_then_deleted(workspace_id):
        scope = found(workspace_id)
        if deletion != "none":
            service.discard(discard, sandbox_id=spec.sandbox_id)
        return scope

    def close_while_deleting(_policy, _sandbox_id, *, before=None):
        if deletion == "running":
            held = supervisor.holding(spec.thread_id)
            context.terminals.delete(spec.thread_id, run, sandbox_held=held)

    monkeypatch.setattr(context, "terminal_scope", found_then_deleted)
    monkeypatch.setattr(type(supervisor.archive_policy), "forget", close_while_deleting)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://sandbox-manager"
    ) as http:
        answer = await http.delete(
            f"/workspaces/{spec.thread_id}/terminals/{run}",
            headers={"X-Agent-Workspace-Token": "host-secret"},
        )

    assert (answer.status_code, answer.json()["state"]) == (200, "closed")
    # While the sandbox exists, the receipt refuses a create request that arrives after this.
    kept = ActionReceipts().read(spec.thread_id, run)
    assert (kept is None) == (deletion != "none")
    assert deletion == "none" or list(ActionReceipts().root.glob("*")) == []


@pytest.mark.parametrize("replacement", [False, True])
def test_discard_does_not_mistake_an_unregistered_container_for_absence(archive_setup, replacement):
    manager, _supervisor, service, identity, spec, _members = archive_setup
    restarted = SandboxDeletionBackupService(
        hooked_supervisor(manager), state_dir=service._state_dir
    )
    discard = replace(identity, request_id="discard-unregistered", archive_key="")
    if replacement:
        manager.current = replace(manager.current, container_id="replacement-container")

    with pytest.raises(SandboxError, match="no shared sandbox membership"):
        restarted.discard(discard, sandbox_id=spec.sandbox_id)

    assert not restarted._directory(discard).joinpath("discard.json").exists()
    assert manager.removals == 0


def test_complete_native_backup_keeps_container_until_verified_commit(archive_setup):
    manager, supervisor, service, identity, spec, members = archive_setup
    receipt = service.prepare(identity)
    assert manager.exports == 1
    assert manager.removals == 0
    # The archive is uploaded from the export and the tar bytes around it,
    # kept private until the request ends.
    kept = [
        service._directory(identity) / name for name in ("archive.head", "container-rootfs.tar")
    ]
    assert [path.stat().st_mode & 0o777 for path in kept] == [0o600, 0o600]
    for action in (
        lambda: supervisor.operation_opened("thread-peer"),
        lambda: supervisor.terminal_opened("thread-origin"),
        lambda: supervisor.register_manifest(spec, members, expected_container_id="container-1"),
    ):
        with pytest.raises(SessionBusy):
            action()
    calls, uploaded = _upload(service, identity, receipt)
    assert uploaded["parts"] == [{"number": 1, "etag": '"etag"'}]
    assert hashlib.sha256(calls[0].content).hexdigest() == receipt["sha256"]
    assert len(calls[0].content) == receipt["size_bytes"]
    with tarfile.open(fileobj=io.BytesIO(calls[0].content)) as bundle:
        manifest = json.load(bundle.extractfile("manifest.json"))
        rootfs = bundle.extractfile("container-rootfs.tar").read()
    assert manifest["rootfs_sha256"] == hashlib.sha256(rootfs).hexdigest()
    assert manifest["credentials_tmpfs_excluded"] is True
    assert {row["native_session_id"] for row in manifest["members"]} == {
        "native-origin",
        "native-peer",
    }
    with tarfile.open(fileobj=io.BytesIO(rootfs)) as bundle:
        assert bundle.extractfile("workspace/repository/file.py").read() == b"retained changes"
        assert (
            bundle.extractfile("agent-state/claude/projects/native-session.json").read()
            == b"native session state"
        )
        assert not any(path.startswith("run/agent-members") for path in bundle.getnames())
    assert manager.removals == 0
    result = service.commit(identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])
    assert result["deleted"]
    assert manager.removals == 1
    assert not supervisor.owns("thread-origin")
    assert not supervisor.owns("thread-peer")
    assert not any(path.exists() for path in kept)
    assert (service._directory(identity) / "deleted.json").exists()
    assert (
        service.commit(identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])
        == result
    )


def _whole_tar(manifest: bytes, rootfs) -> bytes:
    """The archive as ``tarfile`` writes it whole."""
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as bundle:
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest)
        info.mode = 0o600
        bundle.addfile(info, io.BytesIO(manifest))
        bundle.add(rootfs, arcname="container-rootfs.tar", recursive=False)
    return output.getvalue()


def test_the_archive_sent_in_pieces_is_byte_for_byte_the_whole_tar(tmp_path):
    manifest = b'{"format":"cloud-agent-sandbox-archive-v1"}'
    rootfs = tmp_path / "rootfs.partial"
    rootfs.write_bytes(b"")
    head_bytes = len(deletion_backup._archive_head(manifest, rootfs))
    # An export that ends the tar exactly on a record boundary, and others
    # around every block and record edge.
    exact = -(head_bytes + 2 * tarfile.BLOCKSIZE) % tarfile.RECORDSIZE
    sizes = {0, 1, 511, 512, 513, exact - 1, exact, exact + 1, tarfile.RECORDSIZE + 7}
    for size in sorted(sizes):
        rootfs.write_bytes(bytes(range(256)) * (size // 256) + b"x" * (size % 256))
        head = deletion_backup._archive_head(manifest, rootfs)
        tail = deletion_backup._archive_tail(len(head), size)
        assert head + rootfs.read_bytes() + tail == _whole_tar(manifest, rootfs), size


def test_the_receipt_follows_the_durable_archive_it_names(archive_setup, monkeypatch):
    _manager, _supervisor, service, identity, *_ = archive_setup
    events: list[str] = []
    fsync, link, rename = os.fsync, os.link, os.replace

    def recording_fsync(descriptor):
        events.append("fsync " + os.path.basename(os.readlink(f"/proc/self/fd/{descriptor}")))
        fsync(descriptor)

    def recording_link(source, target, *args, **kwargs):
        events.append("link " + os.path.basename(target))
        link(source, target, *args, **kwargs)

    def recording_rename(source, target, *args, **kwargs):
        events.append("rename " + os.path.basename(target))
        rename(source, target, *args, **kwargs)

    monkeypatch.setattr(deletion_backup.os, "fsync", recording_fsync)
    monkeypatch.setattr(deletion_backup.os, "link", recording_link)
    monkeypatch.setattr(deletion_backup.os, "replace", recording_rename)

    service.prepare(identity)

    receipt = events.index("link prepare.json")
    renamed = events.index("rename container-rootfs.tar")
    assert "fsync rootfs.partial" in events[:renamed]
    assert "fsync archive.head" in events[:receipt]
    # The new names are durable too before the receipt that relies on them.
    assert f"fsync {service._directory(identity).name}" in events[renamed:receipt]


def test_upload_leaves_the_checksum_to_s3_instead_of_hashing_again(archive_setup, monkeypatch):
    manager, _supervisor, service, identity, *_ = archive_setup
    receipt = service.prepare(identity)
    export = service._directory(identity) / "container-rootfs.tar"
    original = export.read_bytes()

    def s3(request: httpx.Request) -> httpx.Response:
        digest = base64.b64encode(hashlib.sha256(request.content).digest()).decode()
        intact = digest == request.headers["x-amz-checksum-sha256"]
        return httpx.Response(200 if intact else 400, headers={"ETag": digest} if intact else {})

    def unhashed(_path):
        raise AssertionError("the upload hashed the archive again")

    monkeypatch.setattr(service, "_digest", unhashed)
    monkeypatch.setattr(deletion_backup, "archive_checksums", unhashed)
    # The same size, other bytes: only S3's check of the signed checksum
    # stands between them and the object. Sending them again cannot help.
    export.write_bytes(b"X" + original[1:])
    with pytest.raises(SessionLeaseLost, match="changed on disk"):
        _upload(service, identity, receipt, handler=s3)
    assert not (service._directory(identity) / "upload.json").exists()
    export.write_bytes(original + b"!")
    with pytest.raises(SessionLeaseLost, match="changed on disk"):
        _upload(service, identity, receipt, handler=s3)
    export.write_bytes(original)
    _calls, uploaded = _upload(service, identity, receipt, handler=s3)
    assert [part["number"] for part in uploaded["parts"]] == [1]
    assert manager.removals == 0


@pytest.mark.parametrize("change", ["running", "generation", "container"])
def test_prepare_rejects_running_or_stale_identity(archive_setup, change):
    manager, _supervisor, service, identity, *_ = archive_setup
    if change == "running":
        manager.current = replace(manager.current, running=True, status=ChatSandboxStatus.RUNNING)
    elif change == "generation":
        identity = replace(identity, generation=3)
    else:
        identity = replace(identity, expected_container_id="replacement")
    with pytest.raises(SandboxError):
        service.prepare(identity)
    assert manager.exports == manager.removals == 0


@pytest.mark.parametrize(
    "flags",
    [
        ["initial_archive_preservation_pending"],
        ["stop_archive_pending"],
        ["stop_archive_pending", "stop_archive_blocked"],
        ["orphan_finalization_pending"],
        ["start_archive_completion_pending"],
    ],
    ids=lambda flags: flags[-1],
)
def test_deletion_preserves_lifecycle_archive_fences(
    archive_setup, monkeypatch, lifecycle_flags, flags
):
    manager, supervisor, service, identity, spec, _members = archive_setup
    group = supervisor.state.groups[spec.sandbox_id]
    if "initial_archive_preservation_pending" in flags:
        # A preserved initial archive also holds the snapshot barrier (I5),
        # which refuses with the same message: blind it, so the preservation
        # row itself is what refuses here.
        monkeypatch.setitem(group_lifecycle._HOLDS, Blocker.SNAPSHOTTING, lambda *_args: False)
    lifecycle_flags(group, **dict.fromkeys(flags, True))
    with pytest.raises(SessionBusy, match="lifecycle archive"):
        service.prepare(identity)
    assert manager.exports == 0
    lifecycle_flags(group, **dict.fromkeys(flags, False))
    receipt = service.prepare(identity)
    _upload(service, identity, receipt)
    # The lifecycle barrier is rechecked on receipt replay and commit, even
    # though the matching admin request already holds its own admission fence.
    lifecycle_flags(group, **dict.fromkeys(flags, True))
    with pytest.raises(SessionBusy, match="lifecycle archive"):
        service.prepare(identity)
    with pytest.raises(SessionBusy, match="lifecycle archive"):
        service.commit(identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])
    assert manager.removals == 0


def test_upload_failure_never_deletes_and_abort_releases_barrier(archive_setup):
    manager, supervisor, service, identity, spec, members = archive_setup
    receipt = service.prepare(identity)
    assert _upload(service, identity, receipt, status=503)[1]["parts"] == []
    with pytest.raises(SessionLeaseLost, match="not been uploaded"):
        service.commit(identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])
    assert manager.removals == 0
    aborted = service.abort(identity)
    assert aborted == {
        "request_id": identity.request_id,
        "container_id": identity.expected_container_id,
        "archive_key": identity.archive_key,
        "aborted": True,
        # What S3 got after its upload was dropped is dropped again.
        "upload_ids": ["upload-1"],
    }
    # A control-plane crash or lost abort acknowledgment replays this exact
    # receipt before releasing its durable admission fence.
    assert service.abort(identity) == aborted
    supervisor.register_manifest(spec, members, expected_container_id="container-1")
    assert not (service._directory(identity) / "archive.tar").exists()
    assert not (service._directory(identity) / "archive.head").exists()
    assert not (service._directory(identity) / "container-rootfs.tar").exists()
    with pytest.raises(SessionLeaseLost, match="aborted"):
        service.prepare(identity)


def test_abort_before_prepare_also_returns_complete_identity_receipt(archive_setup):
    manager, supervisor, service, identity, spec, members = archive_setup
    expected = {
        "request_id": identity.request_id,
        "container_id": identity.expected_container_id,
        "archive_key": identity.archive_key,
        "aborted": True,
        "upload_ids": [],
    }
    assert service.abort(identity) == expected
    assert service.abort(identity) == expected
    with pytest.raises(SessionLeaseLost, match="aborted"):
        service.prepare(identity)
    assert manager.exports == 0
    supervisor.register_manifest(spec, members, expected_container_id="container-1")


@pytest.mark.parametrize("change", ["running", "replacement", "checksum", "request", "key"])
def test_commit_refuses_changes_after_backup(archive_setup, change):
    manager, _supervisor, service, identity, *_ = archive_setup
    receipt = service.prepare(identity)
    _upload(service, identity, receipt)
    digest = receipt["sha256"]
    if change == "running":
        manager.current = replace(manager.current, running=True, status=ChatSandboxStatus.RUNNING)
    elif change == "replacement":
        manager.current = replace(manager.current, container_id="replacement")
    elif change == "checksum":
        digest = "0" * 64
    elif change == "request":
        identity = replace(identity, request_id="other-delete")
    else:
        identity = replace(identity, archive_key="other-key")
    with pytest.raises(SandboxError):
        service.commit(identity, sha256=digest, size_bytes=receipt["size_bytes"])
    assert manager.removals == 0


def test_oversized_backup_releases_barrier_without_upload_or_delete(archive_setup):
    manager, supervisor, service, identity, spec, members = archive_setup
    service._max_bytes = 1
    with pytest.raises(SandboxError, match="size limit"):
        service.prepare(identity)
    assert manager.removals == 0
    supervisor.register_manifest(spec, members, expected_container_id="container-1")
    assert not (service._directory(identity) / "archive.tar").exists()
    assert not list(service._directory(identity).iterdir())


def test_parts_whose_answer_was_lost_are_sent_again_and_still_need_a_verified_commit(
    archive_setup,
):
    manager, _supervisor, service, identity, *_ = archive_setup
    receipt = service.prepare(identity)
    lost, first = _upload(service, identity, receipt)
    calls, again = _upload(service, identity, receipt)
    assert first == again
    assert [call.content for call in lost] == [call.content for call in calls]
    assert manager.removals == 0


def test_durable_commit_receipt_recovers_crash_after_container_removal(archive_setup, monkeypatch):
    manager, _supervisor, service, identity, *_ = archive_setup
    receipt = service.prepare(identity)
    _upload(service, identity, receipt)
    append = service._append

    def fail_after_removal(path, value):
        if path.name == "deleted.json":
            raise OSError("simulated crash after docker rm")
        append(path, value)

    monkeypatch.setattr(service, "_append", fail_after_removal)
    with pytest.raises(OSError, match="simulated crash"):
        service.commit(identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])
    assert manager.current is None
    assert (service._directory(identity) / "commit.json").exists()
    restarted = SandboxDeletionBackupService(
        hooked_supervisor(manager), state_dir=service._state_dir
    )
    result = restarted.commit(identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])
    assert result["deleted"]
    assert manager.removals == 1


@pytest.mark.asyncio
async def test_internal_archive_routes_require_host_sandbox_manager_auth(archive_setup):
    manager, supervisor, service, identity, *_ = archive_setup
    app = create_app(
        token="host-secret",
        backend=ProcessBackend(),
        shared_session_supervisor=supervisor,
    )
    app.state.context.deletion_backup = service
    body = {
        "request_id": identity.request_id,
        "generation": identity.generation,
        "expected_container_id": identity.expected_container_id,
        "archive_key": identity.archive_key,
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        response = await client.post(
            "/shared-sandboxes/thread-origin/admin-delete/prepare", json=body
        )
        assert response.status_code == 401
        response = await client.post(
            "/shared-sandboxes/thread-origin/admin-delete/prepare",
            headers={"x-agent-workspace-token": "host-secret"},
            json=body,
        )
        assert response.status_code == 200
        assert response.json()["container_id"] == "container-1"
    assert manager.removals == 0


# -- parts, disk space and aborts of long phases ----------------------------------------


def test_an_export_over_eight_gib_is_sent_from_the_tar_it_was_sealed_in(tmp_path):
    """Such a size does not fit the plain header, which then says 0."""
    rootfs = tmp_path / "container-rootfs.tar"
    size = 9 * 1024**3 + 5
    with rootfs.open("wb") as output:
        output.truncate(size)
    head = deletion_backup._archive_head(b"{}", rootfs)
    (tmp_path / "archive.head").write_bytes(head)
    pieces, stored_bytes = SandboxDeletionBackupService._stored_archive(tmp_path)
    assert pieces[:2] == (head, rootfs)
    assert stored_bytes == sum((len(head), size, len(pieces[2])))
    assert stored_bytes % tarfile.RECORDSIZE == 0
    with rootfs.open("ab") as output:
        output.truncate(size + 1)
    assert SandboxDeletionBackupService._stored_archive(tmp_path) == ((), None)


def test_parts_cover_the_whole_archive_across_the_files_it_is_kept_in(archive_setup):
    _manager, _supervisor, service, identity, *_ = archive_setup
    service._part_bytes = 1000
    receipt = service.prepare(identity)
    bodies = {}

    def s3(request):
        bodies[int(request.url.params["partNumber"])] = request.content
        return httpx.Response(200, headers={"ETag": '"etag"'})

    _upload(service, identity, receipt, handler=s3)
    content = b"".join(body for _number, body in sorted(bodies.items()))
    assert hashlib.sha256(content).hexdigest() == receipt["sha256"]
    assert {len(body) for number, body in bodies.items() if number < len(bodies)} == {1000}
    assert receipt["part_sha256s"] == [
        base64.b64encode(hashlib.sha256(body).digest()).decode()
        for _number, body in sorted(bodies.items())
    ]


def test_a_container_goes_only_once_s3_accepted_every_part_of_one_upload(archive_setup):
    manager, _supervisor, service, identity, *_ = archive_setup
    service._part_bytes = 4096
    receipt = service.prepare(identity)

    def commit():
        return service.commit(identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])

    def accept(numbers):
        def s3(request):
            accepted = int(request.url.params["partNumber"]) in numbers
            return httpx.Response(200 if accepted else 500, headers={"ETag": '"etag"'})

        return s3

    every = set(range(1, len(receipt["part_sha256s"]) + 1))
    _upload(service, identity, receipt, handler=accept({1}), upload_id="first")
    _upload(service, identity, receipt, handler=accept(every - {1}), upload_id="second")
    with pytest.raises(SessionLeaseLost, match="not been uploaded"):
        commit()
    assert manager.removals == 0
    # The first upload may still be the one that is completed: neither forgets its parts.
    _upload(service, identity, receipt, handler=accept(set()), upload_id="third")
    _upload(service, identity, receipt, handler=accept(every - {1}), upload_id="first")
    assert service.prepare(identity)["upload_ids"] == ["first", "second", "third"]
    assert commit()["deleted"]


@pytest.mark.parametrize(
    "changed",
    [
        {"url": "http://archive.s3.amazonaws.com/object"},
        {"url": "https://user:secret@archive.s3.amazonaws.com/object"},
        {"headers": {"Content-Length": "1", "x-amz-checksum-sha256": "x"}},
        {"headers": {}},
    ],
)
def test_a_request_not_bound_to_its_part_is_never_sent(archive_setup, changed):
    _manager, _supervisor, service, identity, *_ = archive_setup
    receipt = service.prepare(identity)
    [signed] = _signed_parts(receipt).values()
    sent = []
    for parts in ({1: replace(signed, **changed)}, {2: signed}):
        with pytest.raises(ValueError, match="sandbox archive upload"):
            _upload(service, identity, receipt, handler=sent.append, parts=parts)
    assert sent == []


def test_an_abort_ends_a_running_export_without_waiting_for_it(tmp_path):
    """The control plane waits two minutes for an abort, and an export may take an hour."""
    exporting = threading.Event()

    def export(_container_id, output, check):
        while True:
            output.write(b"x")
            exporting.set()
            check(0)
            time.sleep(0.01)

    manager, service, identities = _sandboxes(tmp_path, 1, None)
    manager.export_checked = export
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(service.prepare, identities[0])
        assert exporting.wait(10)
        assert service.abort(identities[0])["aborted"]
        with pytest.raises(SessionLeaseLost, match="aborted"):
            running.result(timeout=10)
    assert [item.name for item in service._directory(identities[0]).iterdir()] == ["abort.json"]


def test_a_discard_ends_a_running_export_of_its_request(tmp_path):
    """The worker that asked for it lost the request, but the host does not know that."""
    exporting = threading.Event()

    def export(_container_id, output, check):
        for _ in range(500):
            output.write(b"x")
            exporting.set()
            check(0)
            time.sleep(0.01)

    manager, service, identities = _sandboxes(tmp_path, 1, None)
    manager.export_checked = export
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(service.prepare, identities[0])
        assert exporting.wait(10)
        discarded = service.discard(replace(identities[0], archive_key=""), sandbox_id="sandbox-0")
        with pytest.raises(SessionLeaseLost, match="aborted"):
            running.result(timeout=10)
    assert discarded["deleted"]
    kept = sorted(item.name for item in service._directory(identities[0]).iterdir())
    assert kept == ["discard.json", "discarded.json"]


def test_an_abort_ends_a_running_upload_after_the_parts_in_flight(archive_setup):
    _manager, _supervisor, service, identity, *_ = archive_setup
    service._part_bytes = 256
    receipt = service.prepare(identity)
    assert len(receipt["part_sha256s"]) > 40
    sending = threading.Event()
    calls = []

    def s3(request):
        calls.append(request)
        sending.set()
        while identity.request_id not in service._aborting:
            time.sleep(0.01)
        return httpx.Response(200, headers={"ETag": '"etag"'})

    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(_upload, service, identity, receipt, handler=s3)
        assert sending.wait(10)
        assert service.abort(identity)["aborted"]
        assert len(running.result(timeout=10)[1]["parts"]) == len(calls) <= 8


# -- the manager ends while a transfer runs ---------------------------------------------


def _until_ending(service, reached):
    """Say that a phase got here, and go on once the manager ends."""
    reached.set()
    assert service._ending.wait(10)


def _next_manager(archive_setup):
    """The manager after this one, over the same state directory and container."""
    manager, _supervisor, service, _identity, spec, members = archive_setup
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(spec, members, expected_container_id="container-1")
    return SandboxDeletionBackupService(supervisor, state_dir=service._state_dir)


@pytest.mark.parametrize("phase", ["export", "hash", "disk", "seal"])
def test_an_ending_manager_stops_an_export_and_the_next_one_packs_again(
    archive_setup, monkeypatch, phase
):
    manager, _supervisor, service, identity, *_ = archive_setup
    reached = threading.Event()
    release = threading.Event()
    export, fsync = manager.export_stopped_archive, os.fsync
    chunks = deletion_backup._archive_chunks

    def exporting(spec, *, check, **kwargs):
        answer = export(spec, check=check, **kwargs)
        if phase == "export":
            _until_ending(service, reached)
            check(0)
            raise AssertionError("the export went on")
        return answer

    def reading(path, written, abandoned):
        _until_ending(service, reached)
        assert release.wait(10)
        raise SandboxError("nobody waits for this hash")

    def syncing(descriptor):
        if "rootfs" in os.readlink(f"/proc/self/fd/{descriptor}"):
            reached.set()
            assert release.wait(10)
        fsync(descriptor)

    def sealing(*pieces):
        for index, chunk in enumerate(chunks(*pieces)):
            if index == 1:
                _until_ending(service, reached)
            assert index < 3, "the archive was hashed to its end"
            yield chunk

    with monkeypatch.context() as patch, ThreadPoolExecutor(1) as pool:
        patch.setattr(manager, "export_stopped_archive", exporting)
        if phase == "hash":
            patch.setattr(service, "_digest", reading)
        elif phase == "disk":
            patch.setattr(deletion_backup.os, "fsync", syncing)
        elif phase == "seal":
            patch.setattr(deletion_backup, "_archive_chunks", sealing)
        running = pool.submit(service.prepare, identity)
        assert reached.wait(10)
        started = time.monotonic()
        service.end_transfers()
        with pytest.raises(SandboxError, match="shutting down"):
            running.result(timeout=5)
        assert time.monotonic() - started < 2
        release.set()
    # The partial export is gone, and nothing says that the request was aborted.
    assert list(service._directory(identity).iterdir()) == []
    with pytest.raises(SandboxError, match="shutting down"):
        service.prepare(identity)
    assert _next_manager(archive_setup).prepare(identity)["request_id"] == "delete-1"


def test_an_ending_manager_stops_an_upload_and_the_next_one_sends_the_rest(archive_setup):
    _manager, _supervisor, service, identity, *_ = archive_setup
    service._part_bytes = 256
    receipt = service.prepare(identity)
    sending = threading.Event()

    def s3(request):
        _until_ending(service, sending)
        return httpx.Response(200, headers={"ETag": '"etag"'})

    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(_upload, service, identity, receipt, handler=s3)
        assert sending.wait(10)
        service.end_transfers()
        calls, answer = running.result(timeout=5)
    accepted = {part["number"] for part in answer["parts"]}
    assert len(calls) == len(accepted) <= 8
    with pytest.raises(SandboxError, match="shutting down"):
        _upload(service, identity, receipt)
    assert not (service._directory(identity) / "abort.json").exists()

    service = _next_manager(archive_setup)
    again = service.prepare(identity)
    assert again == {**receipt, "upload_ids": ["upload-1"]}
    rest = {
        number: signed for number, signed in _signed_parts(again).items() if number not in accepted
    }
    _upload(service, identity, again, parts=rest)
    deleted = service.commit(identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"])
    assert deleted["deleted"]


def test_an_upload_is_named_before_s3_gets_a_part_of_it(archive_setup):
    """A manager killed meanwhile could not say afterwards which upload to abort."""
    _manager, _supervisor, service, identity, *_ = archive_setup
    receipt = service.prepare(identity)

    def killed(_request):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _upload(service, identity, receipt, handler=killed)
    assert _next_manager(archive_setup).prepare(identity)["upload_ids"] == ["upload-1"]


def test_a_part_on_its_way_stops_too_when_the_manager_ends(archive_setup):
    """On a slow connection one part takes a minute."""
    _manager, _supervisor, service, identity, *_ = archive_setup
    # All of the archive in one part, of more than one piece.
    _manager.export_stopped_archive = lambda _spec, *, output, **_kwargs: (
        output.write(b"x" * 2_000_000) and {"Id": "container-1"}
    )
    receipt = service.prepare(identity)
    got = []

    class _SlowS3(httpx.BaseTransport):
        def handle_request(self, request):
            for piece in request.stream:
                got.append(len(piece))
                service.end_transfers()
            raise AssertionError("the part was sent to its end")

    service._s3_transport = _SlowS3()
    answer = service.upload(
        identity,
        sha256=receipt["sha256"],
        size_bytes=receipt["size_bytes"],
        upload_id="upload-1",
        parts=_signed_parts(receipt),
    )
    assert answer["parts"] == []
    assert len(got) == 1


@pytest.mark.parametrize("phase", ["prepare", "upload"])
def test_an_ending_manager_begins_no_transfer_that_waited_for_its_turn(archive_setup, phase):
    manager, _supervisor, service, identity, *_ = archive_setup
    receipt = service.prepare(identity) if phase == "upload" else None
    exports = manager.exports
    service._transfers = watched = _WatchedTransfers(1)
    with watched, ThreadPoolExecutor(1) as pool:
        assert watched.asked.acquire(timeout=10)
        if receipt is None:
            waiting = pool.submit(service.prepare, identity)
        else:
            waiting = pool.submit(_upload, service, identity, receipt)
        assert watched.asked.acquire(timeout=10)
        service.end_transfers()
        assert not waiting.done()
        watched.release()
        with pytest.raises(SandboxError, match="shutting down"):
            waiting.result(timeout=5)
        watched.acquire()
    assert manager.exports == exports
    assert not (service._directory(identity) / "sent.json").exists()


@pytest.mark.parametrize(
    ("disk", "size", "reserve"),
    [
        (10 * GIB, 5 * GIB + 1, SCRATCH_DISK_RESERVE_BYTES),
        (100 * GIB, 5 * GIB + 1, 5 * GIB),
        (2_048 * GIB, 5 * GIB + 1, 20 * GIB),
        # A nearly full host can still free itself of what is not large.
        (2_048 * GIB, 5 * GIB, SCRATCH_DISK_RESERVE_BYTES),
    ],
)
def test_a_large_export_leaves_the_running_sandboxes_their_share_of_the_disk(
    archive_setup, monkeypatch, disk, size, reserve
):
    manager, _supervisor, service, identity, *_ = archive_setup
    export = manager.export_stopped_archive

    def sized(spec, *, check, **kwargs):
        check(size)
        return export(spec, check=check, **kwargs)

    free = [reserve + size - 1]
    monkeypatch.setattr(manager, "export_stopped_archive", sized)
    monkeypatch.setattr(
        deletion_backup.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=disk, free=free[0]),
    )
    with pytest.raises(ArchiveNoSpace):
        service.prepare(identity)
    assert manager.exports == 0
    free[0] += 1
    assert service.prepare(identity)["size_bytes"] > 0


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("large", [True, False])
def test_a_nearly_full_disk_takes_a_small_archive_and_refuses_a_large_one(
    archive_setup, monkeypatch, known, large
):
    """An export whose size Docker does not say is judged by what it wrote."""
    manager, _supervisor, service, identity, *_ = archive_setup
    export, exported = manager.export_stopped_archive, []

    def sized(spec, *, output, check, **kwargs):
        size = 6 * GIB if large else 100 * 1024**2
        check(size if known else 0)
        metadata = export(spec, output=output, check=check, **kwargs)
        output.flush()
        exported.append(os.fstat(output.fileno()).st_size)
        if not known:
            # The stand-in's export is small, so the limit is.
            limit = exported[0] - 1 if large else exported[0]
            monkeypatch.setattr(deletion_backup, "_SMALL_ARCHIVE_BYTES", limit)
        check(0)
        return metadata

    monkeypatch.setattr(manager, "export_stopped_archive", sized)
    monkeypatch.setattr(
        deletion_backup.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=2_048 * GIB, free=15 * GIB),
    )
    if not large:
        assert service.prepare(identity)["size_bytes"] > 0
        return
    with pytest.raises(ArchiveNoSpace):
        service.prepare(identity)
    assert len(exported) == (not known)
    assert not (service._directory(identity) / "rootfs.partial").exists()


def _free_bytes(monkeypatch, free):
    """Leave ``free()`` bytes of the disk beyond what archives always leave free."""
    monkeypatch.setattr(
        deletion_backup.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=0, free=SCRATCH_DISK_RESERVE_BYTES + free()),
    )


def test_an_export_that_uses_up_the_disk_stops_and_gives_it_back(tmp_path, monkeypatch):
    """Docker's size was missing or too small, or something else filled the disk."""
    left = [1_000_000]
    _free_bytes(monkeypatch, lambda: left[0])
    written = []

    def export(_container_id, output, check):
        for _ in range(100):
            output.write(b"x" * 1000)
            written.append(1000)
            left[0] -= 200_000
            check(0)

    manager, service, identities = _sandboxes(tmp_path, 1, None)
    manager.export_checked = export
    with pytest.raises(ArchiveNoSpace):
        service.prepare(identities[0])
    assert len(written) == 6
    assert not list(service._directory(identities[0]).iterdir())
    assert service._exporting == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize(
    ("code", "status"), [(errno.ENOSPC, 507), (errno.EDQUOT, 507), (errno.EIO, None)]
)
async def test_the_route_reports_a_disk_that_fills_up_while_it_is_written(
    archive_setup, monkeypatch, code, status, wrapped
):
    """Another program can fill the disk between two checks of the free space."""
    manager, supervisor, service, identity, *_ = archive_setup

    def fail(_spec, **_kwargs):
        try:
            raise OSError(code, os.strerror(code))
        except OSError as exc:
            if wrapped:
                raise SandboxError("export failed") from exc
            raise

    monkeypatch.setattr(manager, "export_stopped_archive", fail)
    app = create_app(
        token="host-secret", backend=ProcessBackend(), shared_session_supervisor=supervisor
    )
    app.state.context.deletion_backup = service
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://sandbox-manager") as http:
        response = await http.post(
            f"/shared-sandboxes/{identity.thread_id}/admin-delete/prepare",
            headers={"X-Agent-Workspace-Token": "host-secret"},
            json={
                "request_id": identity.request_id,
                "generation": identity.generation,
                "expected_container_id": identity.expected_container_id,
                "archive_key": identity.archive_key,
            },
        )
    assert response.status_code == (status or (503 if wrapped else 500))
    assert manager.exports == 0
    # The same sandbox can be packed once there is room.
    assert not (service._directory(identity) / "prepare.json").exists()


def test_what_another_export_has_yet_to_write_is_not_free(tmp_path, monkeypatch):
    _free_bytes(monkeypatch, lambda: 1_000)
    release = threading.Event()
    started = threading.Event()

    def export(container_id, output, check):
        check(600 if container_id == "container-0" else 500)
        started.set()
        assert release.wait(10)
        output.write(b"x")

    manager, service, identities = _sandboxes(tmp_path, 2, None)
    manager.export_checked = export
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(service.prepare, identities[0])
        assert started.wait(10)
        with pytest.raises(ArchiveNoSpace):
            service.prepare(identities[1])
        release.set()
        assert first.result(timeout=10)["request_id"] == "delete-0"


# -- one pass, and sandboxes side by side ----------------------------------------------


def test_the_export_is_hashed_as_it_is_written_and_read_back_once(archive_setup, monkeypatch):
    """Once written, the export was read back whole twice: for its own SHA-256, then the archive's."""
    manager, _supervisor, service, identity, *_ = archive_setup
    pieces = [
        bytes([index + 1]) * (deletion_backup._HASH_CHUNK_BYTES + index) for index in range(3)
    ]
    exported = threading.Event()

    def export(spec, *, container_id, output, max_bytes, check):
        manager.require_stopped_archive(spec, container_id=container_id)
        for piece in pieces:
            output.write(piece)
            output.flush()
            time.sleep(0.05)
        exported.set()
        return {"Id": container_id}

    read_back: list[str] = []
    real_open = Path.open

    def recording_open(self, mode="r", *args, **kwargs):
        if exported.is_set() and "r" in mode and "rootfs" in self.name:
            read_back.append(self.name)
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(manager, "export_stopped_archive", export)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", recording_open)
        receipt = service.prepare(identity)
    assert read_back == ["rootfs.partial"]  # the archive's own digest
    calls, _ = _upload(service, identity, receipt)
    content = calls[0].content
    with tarfile.open(fileobj=io.BytesIO(content)) as bundle:
        manifest_bytes = bundle.extractfile("manifest.json").read()
        rootfs = bundle.extractfile("container-rootfs.tar").read()
    manifest = json.loads(manifest_bytes)
    assert rootfs == b"".join(pieces)
    assert manifest["rootfs_sha256"] == hashlib.sha256(rootfs).hexdigest()
    assert manifest["rootfs_size_bytes"] == len(rootfs)
    directory = service._directory(identity)
    assert content == _whole_tar(manifest_bytes, directory / "container-rootfs.tar")
    assert receipt == {
        "request_id": "delete-1",
        "container_id": "container-1",
        "archive_key": "archives/delete-1.tar",
        "sha256": hashlib.sha256(content).hexdigest(),
        "size_bytes": len(content),
        "part_bytes": deletion_backup.ARCHIVE_PART_BYTES,
        "part_sha256s": [base64.b64encode(hashlib.sha256(content).digest()).decode()],
        "upload_ids": [],
    }


def test_a_failed_export_leaves_no_hashing_behind(archive_setup, monkeypatch):
    manager, supervisor, service, identity, spec, members = archive_setup

    def failing(spec, *, container_id, output, max_bytes, check):
        output.write(b"x" * 3 * deletion_backup._HASH_CHUNK_BYTES)
        output.flush()
        raise SandboxError("sandbox archive filesystem export failed")

    monkeypatch.setattr(manager, "export_stopped_archive", failing)
    with pytest.raises(SandboxError, match="export failed"):
        service.prepare(identity)
    assert not [item for item in threading.enumerate() if item.name == "sandbox-archive-digest"]
    assert not list(service._directory(identity).iterdir())
    supervisor.register_manifest(spec, members, expected_container_id="container-1")


class _Sandboxes:
    """Stopped sandboxes on one host, whose exports a test decides."""

    def __init__(self, export):
        self.backend = SimpleNamespace(uid=10001, gid=10001, image="image", runtime="runc")
        self.stopped: dict[str, ChatSandboxInspection] = {}
        self.started = threading.Semaphore(0)
        self.exports = 0
        self._export = export
        #: An export that also gets the host's ``check``.
        self.export_checked = None

    def add(self, spec, container_id):
        self.stopped[container_id] = ChatSandboxInspection(
            container_id=container_id,
            name=spec.container_name,
            status=ChatSandboxStatus.STOPPED,
            running=False,
            image="image",
            labels=spec.docker_labels(),
            mounts=(),
            networks=(),
        )

    def require_existing(self, spec, *, container_id):
        if container_id not in self.stopped:
            raise SessionLeaseLost("container identity changed")
        return self.stopped[container_id]

    def require_stopped_archive(self, spec, *, container_id):
        return self.require_existing(spec, container_id=container_id)

    def inspect(self, name):
        return next(
            (item for item in self.stopped.values() if name in (item.container_id, item.name)),
            None,
        )

    def export_stopped_archive(self, spec, *, container_id, output, max_bytes, check):
        self.require_stopped_archive(spec, container_id=container_id)
        self.exports += 1
        self.started.release()
        if self.export_checked is not None:
            self.export_checked(container_id, output, check)
        else:
            self._export(container_id, output)
        return {"Id": container_id}

    def remove_stopped_archived(self, spec, *, container_id):
        self.stopped.pop(container_id)


def _sandboxes(tmp_path, count, export):
    """``count`` stopped sandboxes, a deletion identity for each, and the host's backup service."""
    manager = _Sandboxes(export)
    supervisor = hooked_supervisor(manager)
    identities = []
    for index in range(count):
        spec = ChatSandboxSpec(
            thread_id=f"thread-{index}",
            sandbox_id=f"sandbox-{index}",
            generation=2,
            runtime_id="claude-code",
        )
        manager.add(spec, f"container-{index}")
        member = SharedMemberManifest(
            thread_id=f"thread-{index}", native_session_id=f"native-{index}", resident_slot_id=0
        )
        supervisor.register_manifest(spec, [member], expected_container_id=f"container-{index}")
        identities.append(
            ArchiveIdentity(
                f"thread-{index}", f"delete-{index}", 2, f"container-{index}", f"k/{index}.tar"
            )
        )
    return manager, SandboxDeletionBackupService(supervisor, state_dir=tmp_path), identities


def test_another_sandbox_is_backed_up_while_one_exports(tmp_path):
    """One lock for the whole host held every other sandbox's deletion behind an export."""
    release = threading.Event()

    def export(container_id, output):
        if container_id == "container-0":
            # A second backup that waits for this one outlasts it, and so fails the test.
            assert release.wait(30)
        output.write(container_id.encode() * 1_000)

    manager, service, identities = _sandboxes(tmp_path, 2, export)
    with ThreadPoolExecutor(1) as pool:
        held = pool.submit(service.prepare, identities[0])
        assert manager.started.acquire(timeout=10)
        receipt = service.prepare(identities[1])
        _upload(service, identities[1], receipt)
        assert service.abort(identities[1])["aborted"]
        assert not held.done()
        release.set()
        assert held.result(timeout=10)["request_id"] == "delete-0"


def test_one_sandbox_is_never_exported_twice_at_once(tmp_path):
    """A retry of the request waits for it and exports nothing; another request is refused."""
    release = threading.Event()

    def export(container_id, output):
        assert release.wait(10)
        output.write(b"x" * 1_000)

    manager, service, identities = _sandboxes(tmp_path, 1, export)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(service.prepare, identities[0])
        assert manager.started.acquire(timeout=10)
        retry = pool.submit(service.prepare, identities[0])
        with pytest.raises(SessionBusy, match="another sandbox archive"):
            service.prepare(replace(identities[0], request_id="delete-other"))
        assert not retry.done()
        release.set()
        assert first.result(timeout=10) == retry.result(timeout=10)
    assert manager.exports == 1


def test_at_most_two_sandboxes_export_at_once(tmp_path):
    guard = threading.Lock()
    running = [0, 0]  # now, most
    two_running = threading.Event()

    def export(container_id, output):
        with guard:
            running[0] += 1
            running[1] = max(running)
            if running[0] == 2:
                two_running.set()
        # Two exports side by side, then time for a third to join them if it could.
        assert two_running.wait(10)
        time.sleep(0.1)
        output.write(b"x" * 1_000)
        with guard:
            running[0] -= 1

    _manager, service, identities = _sandboxes(tmp_path, 3, export)
    with ThreadPoolExecutor(3) as pool:
        receipts = list(pool.map(service.prepare, identities))
    assert [receipt["request_id"] for receipt in receipts] == ["delete-0", "delete-1", "delete-2"]
    assert running[1] == deletion_backup.MAX_CONCURRENT_TRANSFERS == 2


def test_an_export_in_progress_holds_one_of_the_four_archive_slots(tmp_path):
    """Exports side by side could otherwise each see three pending archives and all go ahead."""
    for index in range(3):
        (tmp_path / f"pending-{index}").mkdir()
        (tmp_path / f"pending-{index}" / "prepare.json").write_text("{}")
    release = threading.Event()

    def export(container_id, output):
        assert release.wait(10)
        output.write(b"x" * 1_000)

    manager, service, identities = _sandboxes(tmp_path, 2, export)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(service.prepare, identities[0])
        assert manager.started.acquire(timeout=10)
        with pytest.raises(SandboxError, match="4 pending") as full:
            service.prepare(identities[1])
        # One comes free, so the request is tried again and does not end.
        assert not isinstance(full.value, SessionBusy)
        release.set()
        assert first.result(timeout=10)["request_id"] == "delete-0"
    assert manager.exports == 1


class _WatchedTransfers(threading.BoundedSemaphore):
    """The host's transfers, telling a test each time a call asks for one."""

    def __init__(self, value):
        super().__init__(value)
        self.asked = threading.Semaphore(0)

    def acquire(self, blocking=True, timeout=None):
        self.asked.release()
        return super().acquire(blocking, timeout)

    __enter__ = acquire


@pytest.mark.parametrize("phase", ["prepare", "upload"])
def test_an_abort_is_not_held_behind_other_sandboxes_transfers(tmp_path, phase):
    """A prepare or upload waiting for a transfer holds no lock its abort needs."""
    release = threading.Event()

    def export(container_id, output):
        if container_id != "container-2":
            assert release.wait(10)
        output.write(container_id.encode() * 1_000)

    manager, service, identities = _sandboxes(tmp_path, 3, export)
    if phase == "upload":
        receipt = service.prepare(identities[2])
        assert manager.started.acquire(timeout=10)
    watched = _WatchedTransfers(deletion_backup.MAX_CONCURRENT_TRANSFERS)
    service._transfers = watched
    sent = []
    with ThreadPoolExecutor(3) as pool:
        held = [pool.submit(service.prepare, identity) for identity in identities[:2]]
        for _ in held:
            assert manager.started.acquire(timeout=10)
        if phase == "prepare":
            waiting = pool.submit(service.prepare, identities[2])
        else:
            waiting = pool.submit(
                _upload,
                service,
                identities[2],
                receipt,
                handler=lambda request: sent.append(request) or httpx.Response(200),
            )
        for _ in range(3):
            assert watched.asked.acquire(timeout=10)
        started = time.monotonic()
        assert service.abort(identities[2])["aborted"]
        assert time.monotonic() - started < 5
        assert not waiting.done()
        release.set()
        with pytest.raises(SessionLeaseLost, match="aborted"):
            waiting.result(timeout=10)
        assert [future.result(timeout=10)["request_id"] for future in held] == [
            "delete-0",
            "delete-1",
        ]
    assert manager.exports == (3 if phase == "upload" else 2)
    assert sent == []


def test_a_discard_meeting_another_requests_commit_is_busy_without_probing_absence(
    archive_setup, monkeypatch
):
    """An archive in progress is no proof of absence."""
    manager, supervisor, service, identity, spec, _members = archive_setup
    receipt = service.prepare(identity)
    _upload(service, identity, receipt)
    removing = threading.Event()
    release = threading.Event()
    remove = manager.remove_stopped_archived

    def held_removal(spec, *, container_id):
        removing.set()
        assert release.wait(10)
        remove(spec, container_id=container_id)

    monkeypatch.setattr(manager, "remove_stopped_archived", held_removal)
    probes = []
    probe = supervisor.admin_deletion_target_absent

    def recorded_probe(*args, **kwargs):
        probes.append(kwargs)
        return probe(*args, **kwargs)

    monkeypatch.setattr(supervisor, "admin_deletion_target_absent", recorded_probe)
    discard = replace(identity, request_id="discard-1", archive_key="")
    with ThreadPoolExecutor(1) as pool:
        committed = pool.submit(
            service.commit, identity, sha256=receipt["sha256"], size_bytes=receipt["size_bytes"]
        )
        assert removing.wait(10)
        with pytest.raises(SessionBusy, match="another sandbox archive"):
            service.discard(discard, sandbox_id=spec.sandbox_id)
        release.set()
        assert committed.result(timeout=10)["deleted"]
    assert probes == []
    assert manager.removals == 1
