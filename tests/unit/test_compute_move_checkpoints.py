"""The archive state a moved Host still needs reaches its new server, and nothing beside it.

The shipped scripts run with the real rsync, below two directories that stand for the servers.
``ssh`` and ``sudo`` are stand-ins: the first runs the transfer key's forced command, as sshd does.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

from cloud_agent.providers.compute.keep_scripts import KEPT
from cloud_agent.providers.compute.transfer_scripts import _ARCHIVE_ROOM, _PUSH, _TRANSFER_RECEIVE
from cloud_agent_host.archive.sandbox_checkpoint_store import SandboxCheckpointStore
from cloud_agent_host.archive.sandbox_initial_uploads import (
    INITIAL_UPLOAD_DIRNAME,
    InitialUploadSpool,
)
from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec
from cloud_agent_host.supervisor.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(shutil.which("rsync") is None, reason="needs rsync")

HOST = "managed-host-1"
SPEC = ChatSandboxSpec(
    thread_id="thread", sandbox_id="asbx_one", generation=2, runtime_id="claude-code"
)
STOPPED = cast(
    "ChatSandboxInspection",
    SimpleNamespace(container_id="c" * 64, started_at="2026-12-24T01:02:03.000000004Z"),
)


class Servers:
    def __init__(self, root: Path) -> None:
        self.source, self.target, self.tools = (root / n for n in ("source", "target", "tools"))
        for server in (self.source, self.target):
            for store in ("docker", "containerd", "cloud-agent-transfer"):
                (server / store).mkdir(parents=True)
        self.tools.mkdir()
        self.commands = root / "commands"
        receive = self.tools / "receive"
        receive.write_text(_TRANSFER_RECEIVE.replace("/var/lib", str(self.target)))
        # The remote command follows the server's name, in several words that sshd joins.
        self._tool(
            "ssh",
            'while [ $# -gt 0 ] && [ "$1" != target ]; do shift; done\nshift || exit 255\n'
            f'echo "$*" >> {self.commands}\n'
            f'SSH_ORIGINAL_COMMAND="$*" exec {sys.executable} -I {receive}\n',
        )
        self._tool("sudo", 'shift\nexec "$@"\n')

    def _tool(self, name: str, script: str) -> None:
        (self.tools / name).write_text("#!/bin/bash\n" + script)
        (self.tools / name).chmod(0o700)

    def state(self, server: Path) -> Path:
        return server / "cloud-agent" / HOST

    def store(self, server: Path) -> SandboxCheckpointStore:
        return SandboxCheckpointStore(self.state(server) / "sandbox-archives/checkpoints")

    def room(self, server: Path) -> dict:
        script = _ARCHIVE_ROOM.replace("/var/lib", str(server))
        params = json.dumps({"host": HOST})
        done = subprocess.run(
            [sys.executable, "-c", script, params], capture_output=True, check=True, timeout=60
        )
        return json.loads(done.stdout)

    def push(self, *, final: bool, room: int | None = None) -> dict:
        # The target's paths go over the wire; the script's own are the source's.
        script = _PUSH.replace("destination + '/var/lib", f"destination + '{self.target}")
        script = script.replace("/var/lib", str(self.source))
        script = script.replace(
            "destination + path", f"destination + path.replace('{self.source}', '{self.target}')"
        )
        params = {
            "address": "target",
            "port": 22,
            "user": "agent",
            "final": final,
            "room": room,
            "streams": 2,
            "host": HOST,
        }
        done = subprocess.run(
            [sys.executable, "-c", script, json.dumps(params)],
            input=b"target ssh-ed25519 T\n",
            env={**os.environ, "PATH": f"{self.tools}:{os.environ['PATH']}"},
            capture_output=True,
            check=True,
            timeout=60,
        )
        return json.loads(done.stdout)


def _files(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): path.read_text()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@pytest.fixture
def servers(tmp_path) -> Servers:
    servers = Servers(tmp_path)
    (servers.source / "docker/container").write_text("the chat")
    state = servers.state(servers.source)
    (state / "upload-receipts").mkdir(parents=True)
    (state / "upload-receipts/one").write_text("uploaded")
    (state / "credential").write_text("the old server's credential")
    assert servers.store(servers.source).owe(SPEC, STOPPED, [], start_seq=7)
    # What a manager that was killed in the middle of a write leaves.
    (state / "sandbox-archives/checkpoints" / f".{'e' * 64}.json.x1y2z3.tmp").write_text("{")
    deletion = state / "sandbox-archives" / ("d" * 64)
    deletion.mkdir()
    (deletion / "container-rootfs.tar").write_text("a packed archive")
    return servers


def test_the_new_server_takes_the_checkpoint_the_last_stop_still_owes(servers):
    assert servers.push(final=False)["copied"] is True
    # The old server still works, and settles what it owes itself.
    assert not servers.state(servers.target).exists()

    assert servers.push(final=True)["copied"] is True

    owed = servers.store(servers.target).owed(SPEC, STOPPED)
    assert owed is not None and owed.start_seq == 7
    [record] = _files(servers.state(servers.target))
    assert record.startswith("sandbox-archives/checkpoints/") and record.endswith(".owed.json")
    assert (servers.target / "docker/container").read_text() == "the chat"


def test_the_final_copy_leaves_everything_else_of_the_new_server_alone(servers):
    state = servers.state(servers.target)
    (state / "sandbox-archives/checkpoints").mkdir(parents=True)
    (state / "credential").write_text("the new server's credential")
    (state / "sandbox-archives/kept").write_text("kept")
    # From an earlier final copy: the old server served again since, and settled it.
    (state / "sandbox-archives/checkpoints/settled.owed.json").write_text("{}")
    (servers.target / "elsewhere").write_text("elsewhere")

    assert servers.push(final=True)["copied"] is True

    found = _files(state)
    assert found.pop("credential") == "the new server's credential"
    assert found.pop("sandbox-archives/kept") == "kept"
    assert [name.split("/")[-1].endswith(".owed.json") for name in found] == [True]
    assert "sandbox-archives/checkpoints/settled.owed.json" not in found
    assert (servers.target / "elsewhere").read_text() == "elsewhere"
    # Every command of the copy is one that the transfer key accepts, to the same places as before.
    places = {line.split()[-1] for line in servers.commands.read_text().splitlines()}
    assert places == {f"{servers.target}/"}


def test_the_final_copy_leaves_what_the_new_server_set_aside(servers):
    aside = servers.target / "containerd" / KEPT / "container"
    aside.mkdir(parents=True)
    (aside / "file").write_text("only here")
    (servers.target / "containerd/old").write_text("dropped")

    assert servers.push(final=True)["copied"] is True

    assert (aside / "file").read_text() == "only here"
    assert not (servers.target / "containerd/old").exists()


def _spool(server: Path, servers: Servers) -> InitialUploadSpool:
    return InitialUploadSpool(
        servers.state(server) / "sandbox-archives" / INITIAL_UPLOAD_DIRNAME / "namespace"
    )


def test_a_first_archive_that_still_waits_for_its_upload_moves_along(servers):
    """The workspace no longer rebuilds it, so the old server holds the only copy."""
    old = _spool(servers.source, servers)
    old.start()
    entry_id = old.entry_id(namespace_sha256="n", sandbox_id="asbx_one", generation=1)
    reserved = old.reserve(entry_id, 100)
    assert reserved is not None
    reserved.stream.write(b"bundle")
    old.commit(old.publish(reserved, marker=b"marker", size=6))
    unfinished = old.reserve("f" * 64, 100)
    assert unfinished is not None

    assert servers.push(final=True)["copied"] is True

    new = _spool(servers.target, servers)
    new.start()
    entry = new.find(entry_id, b"marker")
    assert entry is not None
    digest = hashlib.sha256(b"bundle").hexdigest()
    bundle = new.open_bundle(entry, size=6, sha256=digest)
    assert bundle is not None and bundle.read() == b"bundle"
    assert [entry.entry_id for entry in new.entries()] == [entry_id]
    # What was being written belongs to a capture that is made again.
    moved = servers.state(servers.target) / "sandbox-archives/initial-uploads/namespace"
    assert [path.name for path in moved.iterdir()] == [entry_id]


IDENTITY = ArchiveIdentity(
    thread_id="thread",
    request_id="delete-1",
    generation=2,
    expected_container_id="c" * 64,
    archive_key="sandbox-archives/deletion/asbx_one/delete-1/archive.tar",
)


ARCHIVE = ("archive.head", "container-rootfs.tar")
SENT = ("prepare.json", "sent.json", "upload.json")


def _deletion(servers: Servers, *files: str) -> Path:
    """A deletion on the old server with these files; answers its place on the new one."""
    name = hashlib.sha256(IDENTITY.request_id.encode()).hexdigest()
    directory = servers.state(servers.source) / "sandbox-archives" / name
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir()
    receipt = {"sha256": "a" * 64, "size_bytes": 5}
    prepared = {
        "receipt": receipt,
        "identity": SandboxDeletionBackupService._identity_dict(IDENTITY),
        "spec": {
            "thread_id": "thread",
            "sandbox_id": "asbx_one",
            "generation": 2,
            "runtime_id": "claude-code",
        },
        "parts": {"part_sha256s": ["b" * 64]},
    }
    values = {"prepare.json": prepared, "sent.json": {"upload": [1]}}
    for file in files:
        if file in ARCHIVE:
            (directory / file).write_text("bytes")
        else:
            value = values.get(file, {"receipt": receipt})
            SandboxDeletionBackupService._append(directory / file, value)
    (directory / ".receipt-x1y2z3").write_text("{")
    return servers.state(servers.target) / "sandbox-archives" / name


@pytest.mark.parametrize(
    ("files", "removals"),
    [
        ((*SENT, *ARCHIVE), 1),
        ((*SENT, "commit.json"), 1),
        ((*SENT, "commit.json", *ARCHIVE), 1),
        ((*SENT, "commit.json", "deleted.json"), 0),
    ],
    ids=["sent", "being-removed", "being-removed-with-its-archive", "removed-but-not-answered"],
)
def test_a_deletion_whose_archive_was_sent_is_finished_on_the_new_server(servers, files, removals):
    moved = _deletion(servers, *files)

    assert servers.push(final=True)["copied"] is True

    # With the archive until its removal is authorized: S3 may not have put its parts together.
    left = set(ARCHIVE) if "commit.json" in files else set()
    assert {path.name for path in moved.iterdir()} == set(files) - left
    supervisor = MagicMock()
    service = SandboxDeletionBackupService(supervisor, state_dir=moved.parent)
    assert service.commit(IDENTITY, sha256="a" * 64, size_bytes=5)["deleted"] is True
    assert supervisor.commit_archive.call_count == removals


def test_a_stuck_removal_does_not_bring_its_archive_along_or_keep_an_earlier_copy(servers):
    moved = _deletion(servers, *SENT, *ARCHIVE)
    assert servers.push(final=True)["copied"] is True
    assert set(ARCHIVE) <= {path.name for path in moved.iterdir()}
    _deletion(servers, *SENT, "commit.json", *ARCHIVE)

    assert servers.push(final=True)["copied"] is True

    assert {path.name for path in moved.iterdir()} == {*SENT, "commit.json"}


def test_the_room_is_that_of_what_the_final_copy_takes(servers):
    before = servers.room(servers.source)
    small = before["needed"]
    assert before["lasting"] == small > 0
    moved = _deletion(servers, *SENT, *ARCHIVE)
    archive = servers.state(servers.source) / "sandbox-archives" / moved.name / ARCHIVE[1]
    archive.write_bytes(os.urandom(3_000_000))
    with_archive = servers.room(servers.source)
    assert with_archive["needed"] - small >= 3_000_000
    # It leaves once it is stored, and so does a first archive that waits for its upload.
    assert with_archive["lasting"] - small < 1_000_000
    waiting = servers.state(servers.source) / "sandbox-archives/initial-uploads/namespace/one"
    waiting.mkdir(parents=True)
    (waiting / "bundle").write_bytes(os.urandom(3_000_000))
    with_first = servers.room(servers.source)
    assert with_first["needed"] - with_archive["needed"] >= 3_000_000
    assert with_first["lasting"] == with_archive["lasting"]
    shutil.rmtree(waiting)
    # Its removal is authorized: the archive stays behind.
    (archive.parent / "commit.json").write_text("{}")
    assert servers.room(servers.source)["needed"] - small < 1_000_000

    empty = servers.room(servers.target)
    assert empty["needed"] == 0
    assert empty["free"] > 0


def _waiting(servers: Servers, name: str, size: int) -> Path:
    """A first archive that waits on the old server; answers its place on the new one."""
    entry = _spool(servers.source, servers)._root / (name * 64)
    entry.mkdir(parents=True)
    (entry / "bundle.tar.gz").write_bytes(os.urandom(size))
    (entry / "marker.json").write_text(json.dumps({"sandbox_id": f"asbx_{name * 32}"}))
    (entry / "committed").write_text("")
    return _spool(servers.target, servers)._root / entry.name


def test_a_copy_with_too_little_room_leaves_only_what_does_not_fit(servers):
    """Also when an earlier copy already brought it."""
    small, large = _waiting(servers, "a", 100_000), _waiting(servers, "b", 3_000_000)
    deletion = _deletion(servers, *SENT, *ARCHIVE)
    packed = servers.state(servers.source) / "sandbox-archives" / deletion.name / ARCHIVE[1]
    packed.write_bytes(os.urandom(2_000_000))
    assert "left" not in servers.push(final=True)
    assert large.exists() and (deletion / ARCHIVE[1]).exists()

    answer = servers.push(final=True, room=1_000_000)

    assert answer["copied"] is True
    assert answer["left"].pop("first_bytes") >= 3_000_000
    assert answer["left"] == {"first": 1, "sandbox_ids": [f"asbx_{'b' * 32}"], "packed": 1}
    assert small.exists() and not large.exists()
    # The receipts are there: the archive may have been stored, and its removal authorized.
    assert {path.name for path in deletion.iterdir()} == set(SENT)
    assert servers.store(servers.target).owed(SPEC, STOPPED) is not None
    supervisor = MagicMock()
    service = SandboxDeletionBackupService(supervisor, state_dir=deletion.parent)
    assert service.commit(IDENTITY, sha256="a" * 64, size_bytes=5)["deleted"] is True


def test_the_first_archives_take_the_room_before_the_deletions(servers):
    first = _waiting(servers, "a", 2_000_000)
    deletion = _deletion(servers, *SENT, *ARCHIVE)
    packed = servers.state(servers.source) / "sandbox-archives" / deletion.name / ARCHIVE[1]
    packed.write_bytes(os.urandom(1_000_000))

    answer = servers.push(final=True, room=2_050_000)

    assert answer["left"]["first"] == 0
    assert first.exists()
    assert answer["left"]["packed"] == 1
    assert not (deletion / ARCHIVE[1]).exists()


def test_a_deletion_whose_archive_was_not_sent_is_packed_again_on_the_new_server(servers):
    moved = _deletion(servers, "prepare.json", *ARCHIVE)
    assert servers.push(final=True)["copied"] is True
    assert not moved.exists()


def test_a_later_final_copy_drops_the_archive_an_earlier_one_brought(servers):
    moved = _deletion(servers, *SENT, *ARCHIVE)
    assert servers.push(final=True)["copied"] is True
    finished = (*SENT, "commit.json", "deleted.json")
    _deletion(servers, *finished)

    assert servers.push(final=True)["copied"] is True

    assert {path.name for path in moved.iterdir()} == set(finished)
    # The lists of what to copy are removed again.
    transfer = servers.source / "cloud-agent-transfer"
    assert [path.name for path in transfer.iterdir()] == ["known_hosts"]


def test_a_host_that_never_stored_a_checkpoint_moves_as_before(servers):
    shutil.rmtree(servers.state(servers.source))

    assert servers.push(final=True)["copied"] is True

    assert not servers.state(servers.target).exists()
