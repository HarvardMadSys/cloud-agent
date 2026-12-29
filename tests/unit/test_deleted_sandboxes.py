"""A sandbox whose deletion found no container on its host never gets one there afterwards.

The runner that asks late is one that was frozen during its turn: its lease ended, an administrator
deleted the sandbox, and then it went on.
"""

from __future__ import annotations

import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING

import httpx
import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.process_backend import ProcessBackend
from tests.support.supervisor_stand_ins import StandInManager

from cloud_agent_host.archive.deleted_sandboxes import DeletedSandboxes
from cloud_agent_host.archive.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec, RetainedChatLost
from cloud_agent_host.container.chat_sandbox_models import SandboxRestoreFailed
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest

if TYPE_CHECKING:
    from pathlib import Path

SPEC = ChatSandboxSpec(
    thread_id="athr_never", sandbox_id="asbx_never", generation=1, runtime_id="claude-code"
)
MEMBERS = [SharedMemberManifest(thread_id="athr_never", native_session_id=None, resident_slot_id=0)]
WAIT_S = 10


class _Docker(StandInManager):
    """Docker, with creation and inspection that a test can hold or fail."""

    def __init__(self) -> None:
        super().__init__()
        self.created = 0
        self.creating = threading.Event()
        self.may_create = threading.Event()
        self.may_create.set()
        self.error: Exception | None = None

    def create(self, spec, **kwargs):
        self.creating.set()
        assert self.may_create.wait(WAIT_S)
        self.created += 1
        return super().create(spec, **kwargs)

    def inspect(self, container_name):
        if self.error is not None:
            raise self.error
        return super().inspect(container_name)


def _manager(state_dir: Path, docker: _Docker | None = None):
    """One Sandbox Manager process, as after a restart: its Docker and its state directory stay."""
    supervisor = hooked_supervisor(docker or _Docker())
    return supervisor, SandboxDeletionBackupService(supervisor, state_dir=state_dir)


def _discard(service: SandboxDeletionBackupService, request_id: str = "delete-1"):
    return service.discard_absent(
        request_id,
        thread_id=SPEC.thread_id,
        sandbox_id=SPEC.sandbox_id,
        generation=SPEC.generation,
    )


def test_a_late_create_is_refused_after_the_deletion_and_after_a_restart(tmp_path):
    docker = _Docker()
    supervisor, service = _manager(tmp_path, docker)
    receipt = {
        "request_id": "delete-1",
        "sandbox_id": SPEC.sandbox_id,
        "generation": 1,
        "absent": True,
    }
    assert _discard(service) == receipt
    # The answer was lost, and the control plane asks again.
    assert _discard(service) == receipt

    for current in (supervisor, _manager(tmp_path, docker)[0]):
        with pytest.raises(RetainedChatLost, match="was deleted"):
            current.register_manifest(SPEC, MEMBERS)
    assert docker.created == 0

    other = ChatSandboxSpec(
        thread_id="athr_other", sandbox_id="asbx_other", generation=1, runtime_id="claude-code"
    )
    supervisor.register_manifest(
        other,
        [SharedMemberManifest(thread_id="athr_other", native_session_id=None, resident_slot_id=0)],
    )
    assert docker.created == 1


@pytest.mark.parametrize("registered", [True, False])
def test_a_container_the_host_holds_stays_and_nothing_is_recorded(tmp_path, registered):
    docker = _Docker()
    supervisor, service = _manager(tmp_path, docker)
    if registered:
        supervisor.register_manifest(SPEC, MEMBERS)
    else:
        docker.items[SPEC.container_name] = docker._inspection(SPEC, running=False)

    with pytest.raises(SessionLeaseLost, match="holds a container"):
        _discard(service)

    assert SPEC.container_name in docker.items
    assert not DeletedSandboxes(tmp_path).refuses(SPEC.sandbox_id, 1)
    supervisor.register_manifest(SPEC, MEMBERS)


def test_a_creation_in_progress_refuses_the_deletion(tmp_path):
    docker = _Docker()
    supervisor, service = _manager(tmp_path, docker)
    docker.may_create.clear()
    with ThreadPoolExecutor(1) as pool:
        creation = pool.submit(supervisor.register_manifest, SPEC, MEMBERS)
        try:
            assert docker.creating.wait(WAIT_S)
            with pytest.raises(SessionLeaseLost, match="holds a container"):
                _discard(service)
        finally:
            docker.may_create.set()
        creation.result(WAIT_S)
    assert not DeletedSandboxes(tmp_path).refuses(SPEC.sandbox_id, 1)


def test_a_docker_that_does_not_answer_proves_nothing(tmp_path):
    docker = _Docker()
    _, service = _manager(tmp_path, docker)
    docker.error = SandboxError("Docker did not answer")

    with pytest.raises(SandboxError, match="did not answer"):
        _discard(service)
    assert not DeletedSandboxes(tmp_path).refuses(SPEC.sandbox_id, 1)


def test_a_record_that_cannot_be_written_leaves_the_deletion_unanswered(tmp_path, monkeypatch):
    _, service = _manager(tmp_path)

    def full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("cloud_agent_host.archive.deleted_sandboxes.atomic_replace_bytes", full)
    with pytest.raises(OSError, match="No space left"):
        _discard(service)


@pytest.mark.parametrize("damaged", ["directory", "record"])
def test_a_record_that_cannot_be_read_lets_nothing_be_created(tmp_path, damaged):
    docker = _Docker()
    supervisor, service = _manager(tmp_path, docker)
    if damaged == "directory":
        # A file takes its place, so nothing tells whether the sandbox is recorded.
        (tmp_path / "deleted-sandboxes").write_text("")
    else:
        _discard(service)
        [path] = (tmp_path / "deleted-sandboxes").iterdir()
        path.write_text("")

    with pytest.raises(SandboxError, match="cannot be read"):
        supervisor.register_manifest(SPEC, MEMBERS)
    assert docker.created == 0


def test_a_restore_after_a_deletion_that_failed_is_not_refused(tmp_path):
    """The host's answer was lost, the request ended as failed, and the chat is restored here."""
    docker = _Docker()
    supervisor, service = _manager(tmp_path, docker)
    _discard(service)
    restored = replace(SPEC, generation=SPEC.generation + 1)
    restore = SimpleNamespace(checkpoint_id="ckpt-1")
    docker.remove_superseded = lambda *_args, **_kwargs: None  # type: ignore[attr-defined]
    # The refusal comes first, so this answer shows that the restore was let through. Archives are
    # turned off here.
    with pytest.raises(SandboxRestoreFailed, match="archives are disabled"):
        supervisor.register_manifest(restored, MEMBERS, restore=restore)  # type: ignore[arg-type]


def test_the_leftover_of_a_moved_sandbox_does_not_keep_it_from_coming_back(tmp_path):
    """The ordinary discard also removes what a moved sandbox left on the host it came from."""
    docker = _Docker()
    supervisor, service = _manager(tmp_path, docker)
    identity = ArchiveIdentity(SPEC.thread_id, "superseded-1", 1, "container-old", "")
    service.discard(identity, sandbox_id=SPEC.sandbox_id)

    supervisor.register_manifest(SPEC, MEMBERS)
    assert docker.created == 1


def test_an_empty_container_id_is_never_a_proof(tmp_path):
    supervisor, _ = _manager(tmp_path)
    with pytest.raises(ValueError, match="proves nothing"):
        supervisor.admin_deletion_target_absent(
            SPEC.thread_id, sandbox_id=SPEC.sandbox_id, container_id=""
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("held", [False, True])
async def test_the_route_answers_what_the_control_plane_reads(tmp_path, held):
    docker = _Docker()
    if held:
        docker.items[SPEC.container_name] = docker._inspection(SPEC)
    supervisor, service = _manager(tmp_path, docker)
    app = create_app(
        token="host-secret", backend=ProcessBackend(), shared_session_supervisor=supervisor
    )
    app.state.context.deletion_backup = service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://sandbox-manager"
    ) as http:
        response = await http.post(
            f"/shared-sandboxes/{SPEC.thread_id}/admin-delete/discard-absent",
            headers={"X-Agent-Workspace-Token": "host-secret"},
            json={"request_id": "delete-1", "sandbox_id": SPEC.sandbox_id, "generation": 1},
        )
    assert response.status_code == (409 if held else 200)
    if not held:
        assert response.json() == {
            "request_id": "delete-1",
            "sandbox_id": SPEC.sandbox_id,
            "generation": 1,
            "absent": True,
        }


def test_the_record_is_one_private_file_that_names_the_sandbox(tmp_path):
    deleted = DeletedSandboxes(tmp_path / "state")
    deleted.add(SPEC.sandbox_id, 2)
    [path] = (tmp_path / "state" / "deleted-sandboxes").iterdir()
    assert path.name == hashlib.sha256(SPEC.sandbox_id.encode()).hexdigest() + ".json"
    assert json.loads(path.read_text()) == {"sandbox_id": SPEC.sandbox_id, "generation": 2}
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError, match="needs its id"):
        deleted.add("", 1)
    # An older request that arrives late does not weaken it.
    deleted.add(SPEC.sandbox_id, 1)
    assert deleted.refuses(SPEC.sandbox_id, 2)
