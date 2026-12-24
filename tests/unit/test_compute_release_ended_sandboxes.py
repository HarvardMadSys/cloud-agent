"""What a sandbox that ended leaves in a Host's archive state, as a release reads it.

The control plane may have no record of a checkpoint receipt: it refused it, or the account was
erased with every row of the sandbox. The shipped Host code writes the files, and the shipped
inventory excuses them only when the sandbox's end is recorded.
"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from tests.support.host_docker import Docker, sandbox
from tests.unit.test_compute_host_bootstrap import (
    _REMOVAL,
    INTENT,
    _discarded,
    _host_archives,
    _run_inventory,
    _saved_checkpoint,
)
from tests.unit.test_compute_release_deletions import ABORTED, STEPS, _abort

from cloud_agent_host.archive.sandbox_checkpoint_store import SandboxCheckpointStore
from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec

if TYPE_CHECKING:
    from pathlib import Path

ONE = "asbx_one"
#: Where the end of a sandbox may be recorded besides a deletion on this Host.
ENDED = ("erased", "deleted")
#: Files of ``checkpoints`` that hold no whole receipt.
LEFT = ("owed", "temporary receipt", "temporary owed")


def _path(archives: Path, suffix: str = ".json") -> Path:
    return archives / "checkpoints" / (hashlib.sha256(ONE.encode()).hexdigest() + suffix)


def _leave(archives: Path, what: str) -> Path:
    """A checkpoint still owed, or what a write that was cut short leaves."""
    if what == "owed":
        spec = ChatSandboxSpec(
            thread_id="thread", sandbox_id=ONE, generation=1, runtime_id="claude-code"
        )
        stopped = cast(
            "ChatSandboxInspection",
            SimpleNamespace(container_id="container-1", started_at="2026-12-24T01:02:03Z"),
        )
        store = SandboxCheckpointStore(archives / "checkpoints")
        assert store.owe(spec, stopped, [], start_seq=7)
        return _path(archives, ".owed.json")
    whole = _path(archives, ".json" if what == "temporary receipt" else ".owed.json")
    path = whole.with_name(f".{whole.name}.x1y2z3_a.tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"sandbox_')
    return path


def _deletion(saved: dict[str, Any], **changed: Any) -> dict[str, Any]:
    """A finished deletion of the receipt's sandbox on this Host, without an archive."""
    return {
        "thread_id": "thread",
        "sandbox_id": saved["sandbox_id"],
        "generation": saved["generation"],
        "container_id": saved["container_id"],
        "archive_key": "unused",
        "archived": False,
        "sha256": None,
        "size_bytes": None,
        **changed,
    }


@pytest.fixture
def orphaned(tmp_path, monkeypatch, capsys):
    def run(*, docker: Docker | None = None, **recorded: Any) -> bool:
        return _run_inventory(tmp_path, monkeypatch, capsys, recorded, docker)["orphan_state"]

    return run


@pytest.fixture
def archives(tmp_path) -> Path:
    return _host_archives(tmp_path)


@pytest.mark.parametrize("ended", ENDED)
def test_a_receipt_without_a_record_does_not_keep_the_server_of_a_sandbox_that_is_gone(
    archives, orphaned, ended
):
    saved = _saved_checkpoint(archives)

    assert orphaned() is True
    assert orphaned(**{ended: {"asbx_two": 9}}) is True
    assert orphaned(**{ended: {ONE: saved["generation"] - 1}}) is True
    assert orphaned(**{ended: {ONE: saved["generation"]}}) is False


def test_a_refused_receipt_does_not_keep_the_server_its_sandbox_was_deleted_on(archives, orphaned):
    saved = _saved_checkpoint(archives)
    known = {**saved, "checkpoint_id": "f" * 32}

    assert orphaned(checkpoints={ONE: known}) is True
    assert orphaned(checkpoints={ONE: known}, deletions={"delete-1": _deletion(saved)}) is False
    for changed in ({"sandbox_id": "asbx_two"}, {"generation": saved["generation"] - 1}):
        other = _deletion(saved, **changed)
        assert orphaned(checkpoints={ONE: known}, deletions={"delete-1": other}) is True, changed


def test_a_refused_receipt_needs_the_confirmed_removal_of_its_container(archives, orphaned):
    """The sandbox moved away: only that removal says that nothing of it is left here."""
    saved = _saved_checkpoint(archives)
    removal = {key: saved[key] for key in ("sandbox_id", "generation", "container_id")}
    removal["thread_id"] = "thread"

    assert orphaned(removals={"removal-1": removal}) is False
    # The container of a later generation replaced this one.
    later = {**removal, "generation": saved["generation"] + 1, "container_id": "later"}
    assert orphaned(removals={"removal-1": later}) is False
    for changed in ({"sandbox_id": "asbx_two"}, {"generation": saved["generation"] - 1}):
        assert orphaned(removals={"removal-1": {**removal, **changed}}) is True, changed


def test_a_receipt_whose_container_is_still_there_is_counted(archives, orphaned):
    """By its id, whatever its labels, and whatever the control plane recorded."""
    saved = _saved_checkpoint(archives)
    container = sandbox(saved["container_id"], "sandboxes")
    removal = {key: saved[key] for key in ("sandbox_id", "generation", "container_id")}
    for labels in (container["labels"], {"com.docker.compose.project": INTENT.project}):
        docker = Docker({**container, "labels": labels})
        for recorded in (
            {"erased": {ONE: 9}},
            {"deleted": {ONE: 9}},
            {"deletions": {"delete-1": _deletion(saved)}},
            {"removals": {"removal-1": {**removal, "thread_id": "thread"}}},
        ):
            assert orphaned(docker=docker, **recorded) is True, recorded


@pytest.mark.parametrize(
    "changed",
    [
        {"sandbox_id": "asbx_two"},
        {"generation": "1"},
        {"generation": True},
        {"container_id": None},
        # It names no stored object, so nothing says where the data is.
        {"object_key": ""},
        {"version_id": None},
    ],
)
def test_a_receipt_that_does_not_name_its_sandbox_and_its_object_is_counted(
    archives, orphaned, changed
):
    _saved_checkpoint(archives)
    receipt = json.loads(_path(archives).read_text())
    for value in ({**receipt, **changed}, {k: v for k, v in receipt.items() if k not in changed}):
        _path(archives).write_text(json.dumps(value))
        assert orphaned(erased={ONE: 9, "asbx_two": 9}) is True


@pytest.mark.parametrize("ended", ENDED)
@pytest.mark.parametrize("what", LEFT)
def test_an_unfinished_checkpoint_is_excused_only_once_its_sandbox_is_gone_for_good(
    archives, orphaned, what, ended
):
    _leave(archives, what)
    saved = {"sandbox_id": ONE, "generation": 1, "container_id": "container-1"}

    assert orphaned() is True
    assert orphaned(**{ended: {ONE: 1}}) is False
    assert orphaned(deletions={"delete-1": _deletion(saved)}) is False
    assert orphaned(**{ended: {"asbx_two": 1}}) is True
    # The sandbox lives elsewhere, and nothing says that this checkpoint was ever stored.
    assert orphaned(removals={"removal-1": {**saved, "thread_id": "thread"}}) is True
    # Any sandbox container left here, also of another sandbox.
    for left in ("container-1", "container-2"):
        docker = Docker(sandbox(left, "sandboxes"))
        assert orphaned(**{ended: {ONE: 1}}, docker=docker) is True


@pytest.mark.parametrize("name", ["note", ".note.tmp", "{0}.tmp", ".{0}.json", ".{0}.tar.x.tmp"])
def test_any_other_file_beside_the_receipts_is_counted(archives, orphaned, name):
    path = _path(archives)
    path.parent.mkdir(parents=True)
    path.with_name(name.format(path.stem)).write_text("{}")

    assert orphaned(erased={ONE: 9}) is True


@pytest.mark.parametrize("absent", [False, True])
def test_a_removal_forgotten_with_its_account_does_not_keep_its_server(archives, orphaned, absent):
    _discarded(archives, "superseded-1", absent=absent)

    assert orphaned() is True
    assert orphaned(erased={"sandbox-1": _REMOVAL["generation"]}) is False
    assert orphaned(erased={"sandbox-1": _REMOVAL["generation"] - 1}) is True
    assert orphaned(erased={"sandbox-2": 9}) is True
    # While the sandbox has a row, the removal has its record too.
    assert orphaned(deleted={"sandbox-1": 9}) is True
    docker = Docker(sandbox("container-1", "sandboxes"))
    assert orphaned(erased={"sandbox-1": 9}, docker=docker) is True


@pytest.mark.parametrize("absent", [False, True])
def test_a_forgotten_removal_that_is_not_exactly_finished_is_counted(archives, orphaned, absent):
    _discarded(archives, "superseded-1", absent=absent)
    erased = {"sandbox-1": 9, "sandbox-2": 9}
    directory = archives / hashlib.sha256(b"superseded-1").hexdigest()
    (directory / "archive.head").write_text("retained")
    assert orphaned(erased=erased) is True
    (directory / "archive.head").unlink()
    for path in sorted(directory.iterdir()):
        kept = path.read_text()
        value = json.loads(kept)
        identity = value["identity"]
        for changed in (
            "[]",
            "not json",
            json.dumps({**value, "more": 1}),
            json.dumps({**value, "identity": 1}),
            json.dumps({**value, "identity": {**identity, "archive_key": "elsewhere"}}),
            json.dumps({**value, "identity": {**identity, "request_id": "superseded-2"}}),
            json.dumps({**value, "identity": {**identity, "generation": None}}),
        ):
            path.write_text(changed)
            assert orphaned(erased=erased) is True, (path.name, changed)
        path.unlink()
        assert orphaned(erased=erased) is True, path.name
        path.write_text(kept)
    assert orphaned(erased=erased) is False
    renamed = directory.rename(directory.with_name(hashlib.sha256(b"other").hexdigest()))
    assert orphaned(erased=erased) is True
    directory.symlink_to(renamed, target_is_directory=True)
    assert orphaned(erased=erased) is True


@pytest.mark.parametrize("ended", ENDED)
@pytest.mark.parametrize("step", STEPS)
def test_an_aborted_request_does_not_keep_the_server_of_a_sandbox_gone_since(
    archives, orphaned, step, ended
):
    """It was deleted on another server, after it had moved there."""
    _abort(archives, step)
    aborted = {"delete-1": ABORTED}

    assert orphaned(aborted=aborted) is True
    assert orphaned(aborted=aborted, **{ended: {"sandbox-1": 2}}) is False
    assert orphaned(aborted=aborted, **{ended: {"sandbox-1": 1}}) is True
