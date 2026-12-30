"""The files of containers that Docker could not take back after a move, until their chat is deleted."""

from __future__ import annotations

import errno
import json
import os
import shutil
from dataclasses import replace
from pathlib import Path
from subprocess import CalledProcessError

import httpx
import pytest
import yaml
from tests.support.archive_policy import hooked_supervisor
from tests.support.process_backend import ProcessBackend
from tests.unit.test_compute_host_bootstrap import _host_archives, _run_inventory
from tests.unit.test_sandbox_deletion_backup import _Manager, _upload
from tests.unit.test_unreadable_container import SPECS, _Host

from cloud_agent.application.compute.superseded_removal import discard_container
from cloud_agent.providers.compute.keep_scripts import _LIST_ASIDE, _PUT_BACK, _SET_ASIDE, KEPT
from cloud_agent.sandbox_manager.sandbox_commands import held_sandboxes
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.archive.aside_containers import DEFAULT_ASIDE_DIR
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_GENERATION_LABEL,
    CHAT_SANDBOX_ID_LABEL,
    CHAT_THREAD_LABEL,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.supervisor.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)

IDENTITY = ArchiveIdentity("thread-origin", "delete-1", 2, "container-1", "")
COMPOSE = Path(__file__).parents[2] / "deploy/host/docker-compose.sandbox.yml"


def _set_aside(directory: Path, name: str, *, sandbox: str = "sandbox-1", generation: int = 2):
    place = directory / name
    for part in ("own/upper", "init", "container"):
        (place / part).mkdir(parents=True)
    (place / "own/upper/secret.txt").write_text("the owner's file")
    (place / "own/upper/link").symlink_to("/etc")
    labels = {
        CHAT_SANDBOX_ID_LABEL: sandbox,
        CHAT_THREAD_LABEL: "thread-origin",
        CHAT_GENERATION_LABEL: str(generation),
    }
    (place / "container/config.v2.json").write_text(
        json.dumps({"ID": name, "Config": {"Labels": labels}})
    )
    (place / "parent").write_text("sha256:base")
    (place / "complete").write_text("")
    return place


def _service(tmp_path, *, container: bool = False, supervisor=None):
    spec = ChatSandboxSpec(
        thread_id="thread-origin", sandbox_id="sandbox-1", generation=2, runtime_id="claude-code"
    )
    manager = _Manager(spec)
    supervisor = supervisor or hooked_supervisor(manager)
    if container:
        member = SharedMemberManifest(
            thread_id="thread-origin", native_session_id="native", resident_slot_id=0
        )
        supervisor.register_manifest(spec, [member], expected_container_id="container-1")
    else:
        manager.current = None
    return SandboxDeletionBackupService(
        supervisor, state_dir=tmp_path / "state", aside_dir=tmp_path / "aside"
    )


def _delete(service: SandboxDeletionBackupService, how: str) -> None:
    if how == "never-recorded":
        named = {"thread_id": "thread-origin", "sandbox_id": "sandbox-1", "generation": 2}
        assert service.discard_absent("delete-1", **named)["absent"] is True
    elif how == "archived":
        identity = replace(IDENTITY, archive_key="k/1.tar")
        receipt = service.prepare(identity)
        _upload(service, identity, receipt)
        stored = {"sha256": receipt["sha256"], "size_bytes": receipt["size_bytes"]}
        assert service.commit(identity, **stored)["deleted"] is True
    else:
        assert service.discard(IDENTITY, sandbox_id="sandbox-1")["deleted"] is True


HOWS = ("absent", "present", "archived", "never-recorded")


@pytest.mark.parametrize("how", HOWS)
def test_deleting_a_chat_deletes_what_a_move_set_aside_of_it(tmp_path, monkeypatch, how):
    monkeypatch.setattr(
        shutil, "disk_usage", lambda _path: shutil._ntuple_diskusage(2**50, 0, 2**50)
    )
    aside = tmp_path / "aside"
    _set_aside(aside, "container-1")
    _set_aside(aside, "container-0", generation=1)
    others = [
        _set_aside(aside, "container-2", generation=3),
        _set_aside(aside, "container-3", sandbox="sandbox-2"),
    ]

    _delete(_service(tmp_path, container=how in ("present", "archived")), how)

    assert sorted(aside.iterdir()) == others


def test_a_deletion_that_left_files_is_not_reported_as_done(tmp_path, monkeypatch):
    place = _set_aside(tmp_path / "aside", "container-1")
    service = _service(tmp_path)
    remove = shutil.rmtree

    def fails(path, *args, **kwargs):
        if Path(path).name == "init":
            raise OSError("Input/output error")
        remove(path, *args, **kwargs)

    with monkeypatch.context() as broken:
        broken.setattr(shutil, "rmtree", fails)
        with pytest.raises(SandboxError, match="set aside could not be removed"):
            service.discard(IDENTITY, sandbox_id="sandbox-1")
    assert place.exists()

    assert service.discard(IDENTITY, sandbox_id="sandbox-1")["deleted"] is True
    assert not place.exists()


def test_a_repeated_deletion_deletes_what_a_move_brought_since(tmp_path):
    """Its receipts moved with the Host, so the answer comes from them."""
    service = _service(tmp_path)
    _delete(service, "absent")
    place = _set_aside(tmp_path / "aside", "container-1")

    _delete(service, "absent")

    assert not place.exists()


def test_what_was_set_aside_is_listed_like_a_stopped_container(tmp_path):
    aside = tmp_path / "aside"
    service = _service(tmp_path)
    assert service.aside.rows() == []
    _set_aside(aside, "container-1")
    (aside / "half-made").mkdir()

    assert service.aside.rows() == [
        {
            "sandbox_id": "sandbox-1",
            "origin_thread_id": "thread-origin",
            "generation": 2,
            "container_id": "container-1",
            "running": False,
        }
    ]


@pytest.mark.asyncio
async def test_the_control_plane_finds_and_deletes_what_was_set_aside(tmp_path, monkeypatch):
    """As the erasure of an account and the release of a server do it: list, then delete by id."""
    place = _set_aside(tmp_path / "aside", "container-lost")
    supervisor = _Host(monkeypatch, running=False).supervisor()
    service = _service(tmp_path, supervisor=supervisor)
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="secret",
        shared_session_supervisor=supervisor,
    )
    app.state.context.deletion_backup = service
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
        manager = SandboxManagerClient("http://manager", "secret", client=client)
        [held] = [row for row in await held_sandboxes(manager) if row["sandbox_id"] == "sandbox-1"]
        assert held["container_id"] == "container-lost" and held["running"] is False
        assert await discard_container(manager, {**held, "request_id": "delete-1"})
        left = {row["sandbox_id"] for row in await held_sandboxes(manager)}
        assert left == {spec.sandbox_id for spec in SPECS}
    assert not place.exists()


def test_a_server_with_files_set_aside_is_not_released(tmp_path, monkeypatch, capsys):
    _host_archives(tmp_path)
    aside = tmp_path / "machine/var/lib/containerd" / KEPT
    aside.mkdir(parents=True)
    assert _run_inventory(tmp_path, monkeypatch, capsys)["orphan_state"] is False

    _set_aside(aside, "container-1")

    found = _run_inventory(tmp_path, monkeypatch, capsys)
    assert found["orphan_state"] is True and found["container_ids"] == []


def test_the_sandbox_manager_sees_the_directory_a_move_uses():
    volumes = yaml.safe_load(COMPOSE.read_text())["services"]["sandbox-manager"]["volumes"]
    assert f"/var/lib/containerd/{KEPT}:{DEFAULT_ASIDE_DIR}" in volumes


# ── the scripts on the replacement ────────────────────────────────────

_CTR = """#!/bin/sh
shift 2
echo "$*" >> "$MACHINE/ctr.log"
case "$1 $2" in
  "version ") [ -z "$CTR_DOWN" ] || { echo "ctr: connection refused" >&2; exit 1; } ;;
  "snapshots ls")
    [ -z "$CTR_FAILS" ] || { echo "ctr: context deadline exceeded" >&2; exit 1; }
    printf 'KEY     PARENT KIND\nsha256:base      Committed\n' ;;
  *) exit 1 ;;
esac
"""


@pytest.fixture
def replacement(tmp_path, monkeypatch, capsys):
    """Runs a script on a machine whose containerd has the files of no container."""
    machine, tools = tmp_path / "machine", tmp_path / "tools"
    (machine / "var/lib/docker/containers").mkdir(parents=True)
    tools.mkdir()
    for name, text in {"ctr": _CTR, "systemctl": "#!/bin/sh\n"}.items():
        (tools / name).write_text(text)
        (tools / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    monkeypatch.setenv("MACHINE", str(machine))
    monkeypatch.setattr("time.sleep", lambda _seconds: None)

    def run(script, *names, deleted=(), fails="", down=""):
        monkeypatch.setenv("CTR_FAILS", fails)
        monkeypatch.setenv("CTR_DOWN", down)
        monkeypatch.setattr(
            "sys.argv", ["remote", json.dumps({"containers": names, "deleted": deleted})]
        )
        exec(script.replace("'/var/lib/", f"'{machine}/var/lib/"), {})
        return json.loads(capsys.readouterr().out)

    run.machine = machine
    return run


def _docker_knows(machine: Path, name: str, driver: str) -> None:
    place = machine / "var/lib/docker/containers" / name
    place.mkdir()
    (place / "config.v2.json").write_text(json.dumps({"ID": name, "Driver": driver}))


@pytest.mark.parametrize("script", [_SET_ASIDE, _PUT_BACK], ids=["set-aside", "put-back"])
def test_a_containerd_that_does_not_say_what_it_has_ends_the_copy(replacement, script):
    """Nothing is deleted then: the copy that would delete the containers comes after this."""
    if script is _SET_ASIDE:
        _docker_knows(replacement.machine, "container-1", "overlayfs")
        assert replacement(script, "container-1") == {"set_aside": True}
    place = _set_aside(replacement.machine / "var/lib/containerd" / KEPT, "container-2")
    with pytest.raises(CalledProcessError):
        replacement(script, "container-1", "container-2", fails="yes")
    assert (place / "own/upper/secret.txt").exists()


@pytest.mark.parametrize("script", [_SET_ASIDE, _PUT_BACK], ids=["set-aside", "put-back"])
def test_without_containerd_nothing_is_copied_over_the_containers(replacement, script):
    _set_aside(replacement.machine / "var/lib/containerd" / KEPT, "container-1")
    with pytest.raises(SystemExit, match="containerd is not ready"):
        replacement(script, "container-1", down="yes")


def test_files_that_containerd_does_not_take_stay_aside(replacement):
    place = _set_aside(replacement.machine / "var/lib/containerd" / KEPT, "container-1")
    answer = replacement(_PUT_BACK, "container-1")
    assert (answer["back"], answer["aside"], answer["gone"]) == ([], ["container-1"], [])
    assert (place / "own/upper/secret.txt").exists()


def test_only_the_files_of_deleted_sandboxes_are_dropped(replacement):
    """A chat that goes on with a new container is not asked for by its earlier one."""
    aside = replacement.machine / "var/lib/containerd" / KEPT
    for name in ("resumed", "deleted", "lost"):
        _set_aside(aside, name, sandbox=f"sandbox-{name}")
    (_set_aside(aside, "half-made") / "complete").unlink()
    (aside / "unreadable").mkdir()
    (aside / "unreadable/complete").write_text("")
    _set_aside(aside, "back-again")
    _docker_knows(replacement.machine, "back-again", "overlayfs")

    listed = replacement(_LIST_ASIDE)["sandboxes"]
    assert listed["resumed"] == "sandbox-resumed" and "unreadable" not in listed
    answer = replacement(_PUT_BACK, "lost", deleted=("deleted",))

    assert {place.name for place in aside.iterdir()} == {"resumed", "lost", "unreadable"}
    assert (aside / "resumed/own/upper/secret.txt").exists()
    assert (answer["back"], answer["aside"], answer["gone"]) == ([], ["lost"], [])


@pytest.mark.parametrize("script", [_SET_ASIDE, _PUT_BACK], ids=["set-aside", "put-back"])
def test_a_mark_that_cannot_be_read_drops_nothing(replacement, monkeypatch, script):
    """From Python 3.14 on ``Path.exists`` answers False when the disk cannot be read."""
    place = _set_aside(replacement.machine / "var/lib/containerd" / KEPT, "container-1")
    _docker_knows(replacement.machine, "container-2", "overlayfs")
    stat = os.stat

    def unreadable(path, *args, **kwargs):
        if str(path).endswith("/complete"):
            raise OSError(errno.EIO, "Input/output error")
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", unreadable)
    monkeypatch.setattr(Path, "exists", os.path.exists)

    replacement(script, "container-1")

    assert (place / "own/upper/secret.txt").read_text() == "the owner's file"


def test_a_server_without_files_set_aside_lists_none(replacement):
    assert replacement(_LIST_ASIDE) == {"sandboxes": {}}


@pytest.mark.parametrize("driver", ["overlayfs", "overlay2"])
def test_a_container_that_nothing_is_left_of_is_reported(replacement, driver):
    _docker_knows(replacement.machine, "sandbox-manager", driver)
    _docker_knows(replacement.machine, "container-2", driver)
    assert replacement(_PUT_BACK, "container-1", "container-2") == {
        "back": [],
        "aside": [],
        "gone": ["container-1"],
        "classic_store": driver == "overlay2",
    }
