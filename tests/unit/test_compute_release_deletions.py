"""What a finished sandbox deletion leaves on its Host, as a release reads it.

The shipped Host code writes the receipts and the shipped inventory reads them. Only a deletion the
control plane recorded as finished, with every receipt and nothing else on the disk, is excused, and
an aborted request only once the sandbox was deleted or removed.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.host_docker import Docker, sandbox
from tests.unit.test_compute_host_bootstrap import INTENT, _host_archives, _run_inventory
from tests.unit.test_sandbox_deletion_backup import _Manager, _upload

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.supervisor.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)

KEY = "sandbox-archives/deletion/sandbox-1/delete-1/archive.tar"
IDENTITY = ArchiveIdentity("thread-origin", "delete-1", 2, "container-1", KEY)
#: The ways a deletion ends: its archive stored, the container removed without one, and the archive
#: given up at each step it may have reached.
ENDS = ("archived", "discarded", "absent", "packed", "sent", "aborted", "aborted_early")
#: One for each form of a deletion's last receipts.
FORMS = ("archived", "discarded", "absent")


def _service(archives, *, registered=True):
    spec = ChatSandboxSpec(
        thread_id="thread-origin", sandbox_id="sandbox-1", generation=2, runtime_id="claude-code"
    )
    manager = _Manager(spec)
    supervisor = hooked_supervisor(manager)
    if registered:
        members = [
            SharedMemberManifest(
                thread_id="thread-origin", native_session_id="native", resident_slot_id=0
            )
        ]
        supervisor.register_manifest(spec, members, expected_container_id="container-1")
    else:
        manager.current = None
    return SandboxDeletionBackupService(supervisor, state_dir=archives)


def _delete(archives, how):
    """Finish a deletion on the Host; the record the control plane keeps of it."""
    service = _service(archives, registered=how != "absent")
    recorded = {
        "thread_id": "thread-origin",
        "sandbox_id": "sandbox-1",
        "generation": 2,
        "container_id": "container-1",
        "archive_key": KEY,
        "archived": how == "archived",
        "sha256": None,
        "size_bytes": None,
    }
    if how == "aborted_early":
        service.abort(IDENTITY)
    elif how not in ("discarded", "absent"):
        receipt = service.prepare(IDENTITY)
        if how != "packed":
            _upload(service, IDENTITY, receipt)
        if how == "aborted":
            service.abort(IDENTITY)
        if how == "archived":
            stored = {"sha256": receipt["sha256"], "size_bytes": receipt["size_bytes"]}
            assert service.commit(IDENTITY, **stored)["deleted"] is True
            return {**recorded, **stored}
    done = service.discard(replace(IDENTITY, archive_key=""), sandbox_id="sandbox-1")
    assert done["deleted"] is True
    return recorded


def _directory(archives):
    return archives / hashlib.sha256(b"delete-1").hexdigest()


def _orphaned(tmp_path, monkeypatch, capsys, deletions, *, docker=None, **recorded) -> bool:
    recorded = {"checkpoints": {}, "removals": {}, "deletions": deletions, **recorded}
    return _run_inventory(tmp_path, monkeypatch, capsys, recorded, docker)["orphan_state"]


@pytest.mark.parametrize("how", ENDS)
def test_a_finished_deletion_does_not_keep_its_server(tmp_path, monkeypatch, capsys, how):
    archives = _host_archives(tmp_path)
    recorded = _delete(archives, how)
    assert any(_directory(archives).iterdir())

    assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": recorded}) is False
    # The same files under a request the control plane does not know as finished.
    assert _orphaned(tmp_path, monkeypatch, capsys, {}) is True
    assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-2": recorded}) is True


@pytest.mark.parametrize("how", FORMS)
@pytest.mark.parametrize(
    "changed",
    [
        {"thread_id": "thread-other"},
        {"sandbox_id": "sandbox-other"},
        {"generation": 3},
        {"container_id": "container-other"},
    ],
)
def test_a_deletion_of_another_sandbox_is_counted(tmp_path, monkeypatch, capsys, how, changed):
    archives = _host_archives(tmp_path)
    recorded = _delete(archives, how)

    assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": {**recorded, **changed}}) is True


@pytest.mark.parametrize(
    "changed",
    [{"archive_key": "elsewhere"}, {"sha256": "f" * 64}, {"size_bytes": 1}, {"archived": False}],
)
def test_an_archive_other_than_the_stored_one_is_counted(tmp_path, monkeypatch, capsys, changed):
    archives = _host_archives(tmp_path)
    recorded = _delete(archives, "archived")

    assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": {**recorded, **changed}}) is True


@pytest.mark.parametrize("how", FORMS)
@pytest.mark.parametrize("name", ["archive.head", "container-rootfs.tar", "rootfs.partial", "note"])
def test_a_file_besides_the_receipts_is_counted(tmp_path, monkeypatch, capsys, how, name):
    """The first three are what a deletion's archive is sent from."""
    archives = _host_archives(tmp_path)
    recorded = _delete(archives, how)
    (_directory(archives) / name).write_bytes(b"retained")

    assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": recorded}) is True


@pytest.mark.parametrize("how", ENDS)
def test_every_missing_receipt_of_the_last_steps_is_counted(tmp_path, monkeypatch, capsys, how):
    """An unfinished deletion: the container, or its only copy, may still be there."""
    archives = _host_archives(tmp_path)
    recorded = _delete(archives, how)
    required = {
        "archived": ("prepare.json", "sent.json", "upload.json", "commit.json", "deleted.json")
    }.get(how, ("discard.json", "discarded.json"))
    for name in required:
        path = _directory(archives) / name
        kept = path.read_bytes()
        path.unlink()
        assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": recorded}) is True, name
        path.write_bytes(kept)
    assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": recorded}) is False


@pytest.mark.parametrize("how", ENDS)
def test_every_changed_receipt_is_counted(tmp_path, monkeypatch, capsys, how):
    archives = _host_archives(tmp_path)
    recorded = _delete(archives, how)
    for path in sorted(_directory(archives).iterdir()):
        kept = path.read_text()
        value = json.loads(kept)
        changes = [
            "{}",
            "not json",
            json.dumps({**value, "more": True}),
            *(json.dumps({**value, field: {"other": 1}}) for field in value),
            *(json.dumps({key: value[key] for key in value if key != field}) for field in value),
        ]
        for changed in changes:
            if path.name == "sent.json" and changed == "{}" and how != "archived":
                continue
            path.write_text(changed)
            orphaned = _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": recorded})
            assert orphaned is True, (path.name, changed)
        path.write_text(kept)
    assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": recorded}) is False


def test_an_archive_whose_parts_were_not_all_stored_is_counted(tmp_path, monkeypatch, capsys):
    archives = _host_archives(tmp_path)
    recorded = _delete(archives, "archived")
    for parts in ([], [2], [1, 2]):
        (_directory(archives) / "sent.json").write_text(json.dumps({"upload-1": parts}))
        assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": recorded}) is True


def test_receipts_reached_through_a_link_are_counted(tmp_path, monkeypatch, capsys):
    archives = _host_archives(tmp_path)
    recorded = _delete(archives, "archived")
    directory = _directory(archives)
    moved = directory.rename(tmp_path / "elsewhere")
    directory.symlink_to(moved, target_is_directory=True)

    assert _orphaned(tmp_path, monkeypatch, capsys, {"delete-1": recorded}) is True


#: The steps an archive may have reached when its request was aborted.
STEPS = ("nothing", "packed", "sent")
#: The aborted request, as the control plane recorded it.
ABORTED = {
    "thread_id": "thread-origin",
    "sandbox_id": "sandbox-1",
    "generation": 2,
    "container_id": "container-1",
    "archive_key": KEY,
}
LATER = replace(IDENTITY, request_id="delete-2", archive_key="")


def _abort(archives, step) -> SandboxDeletionBackupService:
    """Abort a deletion's archive at one step, which leaves the container where it is."""
    service = _service(archives)
    if step != "nothing":
        receipt = service.prepare(IDENTITY)
        if step == "sent":
            _upload(service, IDENTITY, receipt)
    service.abort(IDENTITY)
    return service


def _abort_then_delete(archives, step) -> dict[str, dict]:
    """The same, and the administrator's next request then deletes the sandbox."""
    assert _abort(archives, step).discard(LATER, sandbox_id="sandbox-1")["deleted"] is True
    done = {**ABORTED, "archive_key": "unused", "archived": False}
    return {"delete-2": {**done, "sha256": None, "size_bytes": None}}


@pytest.mark.parametrize("step", STEPS)
def test_an_aborted_request_does_not_keep_the_server_of_a_sandbox_deleted_since(
    tmp_path, monkeypatch, capsys, step
):
    archives = _host_archives(tmp_path)
    deletions = _abort_then_delete(archives, step)

    def orphaned(aborted) -> bool:
        recorded = {"aborted": {"delete-1": aborted}}
        return _orphaned(tmp_path, monkeypatch, capsys, deletions, **recorded)

    assert orphaned(ABORTED) is False
    assert _orphaned(tmp_path, monkeypatch, capsys, deletions) is True
    for changed in (
        {"thread_id": "thread-other"},
        {"container_id": "container-other"},
        {"archive_key": "elsewhere"},
        # The sandbox came back at a later generation than the recorded deletion.
        {"generation": 3},
        {"sandbox_id": "sandbox-other"},
    ):
        assert orphaned({**ABORTED, **changed}) is True, changed


@pytest.mark.parametrize("step", STEPS)
def test_an_aborted_request_alone_keeps_its_server(tmp_path, monkeypatch, capsys, step):
    """Nothing says that the sandbox is gone, though Docker no longer lists it."""
    archives = _host_archives(tmp_path)
    _abort(archives, step)
    recorded = {"aborted": {"delete-1": ABORTED}}

    assert _orphaned(tmp_path, monkeypatch, capsys, {}, **recorded) is True
    # Removed as a container that a moved sandbox left behind.
    removal = {key: value for key, value in ABORTED.items() if key != "archive_key"}
    recorded["removals"] = {"removal-1": removal}
    assert _orphaned(tmp_path, monkeypatch, capsys, {}, **recorded) is False
    recorded["removals"] = {"removal-1": {**removal, "generation": 1}}
    assert _orphaned(tmp_path, monkeypatch, capsys, {}, **recorded) is True


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize("labelled", [True, False])
def test_an_aborted_request_whose_container_is_still_there_is_counted(
    tmp_path, monkeypatch, capsys, step, running, labelled
):
    """By its id, whatever its state or labels, and whatever the control plane recorded."""
    archives = _host_archives(tmp_path)
    deletions = _abort_then_delete(archives, step)
    container = {**sandbox("container-1", "sandboxes"), "running": running}
    if not labelled:
        container["labels"] = {"com.docker.compose.project": INTENT.project}
    recorded = {"aborted": {"delete-1": ABORTED}, "docker": Docker(container)}

    assert _orphaned(tmp_path, monkeypatch, capsys, deletions, **recorded) is True


@pytest.mark.parametrize("step", STEPS)
def test_an_aborted_request_that_left_more_than_its_receipts_is_counted(
    tmp_path, monkeypatch, capsys, step
):
    """A part of its archive, or a sign that it went on after all."""
    archives = _host_archives(tmp_path)
    deletions = _abort_then_delete(archives, step)
    recorded = {"aborted": {"delete-1": ABORTED}}
    for name in (
        "archive.head",
        "container-rootfs.tar",
        "rootfs.partial",
        "commit.json",
        "deleted.json",
        "discard.json",
        "discarded.json",
        "note",
    ):
        extra = _directory(archives) / name
        extra.write_text("{}")
        assert _orphaned(tmp_path, monkeypatch, capsys, deletions, **recorded) is True, name
        extra.unlink()
    assert _orphaned(tmp_path, monkeypatch, capsys, deletions, **recorded) is False


@pytest.mark.parametrize("step", STEPS)
def test_a_changed_or_missing_receipt_of_an_aborted_request_is_counted(
    tmp_path, monkeypatch, capsys, step
):
    archives = _host_archives(tmp_path)
    deletions = _abort_then_delete(archives, step)
    recorded = {"aborted": {"delete-1": ABORTED}}
    for path in sorted(_directory(archives).iterdir()):
        kept = path.read_text()
        for changed in ("not json", json.dumps({**json.loads(kept), "more": True})):
            path.write_text(changed)
            assert _orphaned(tmp_path, monkeypatch, capsys, deletions, **recorded) is True, path
        path.write_text(kept)
    (_directory(archives) / "abort.json").unlink()
    if step != "nothing":
        assert _orphaned(tmp_path, monkeypatch, capsys, deletions, **recorded) is True
