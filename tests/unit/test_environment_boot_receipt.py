"""A boot counts as prepared only by a receipt of exactly that boot."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.unit.test_environment_idle_boot import _booted, _installed
from tests.unit.test_shared_session_supervisor import (
    _HELD_S,
    _UNBLOCKED_S,
    _in_thread,
    _Manager,
    _members,
    _spec,
)

from cloud_agent_host.container.chat_sandbox import ChatSandboxStatus
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment.environment_preparation import prepared_in
from cloud_agent_host.supervisor import group_history
from cloud_agent_shared.environment import BoundEnvironment


def _restarted(tmp_path, *, read_while: str):
    """A group whose receipt prepared boot-one, which stopped; its next start is boot-two."""
    manager, supervisor, lease, preparer = _booted(tmp_path, _installed())
    name = _spec().container_name
    backend = SimpleNamespace(manager=manager, spec=_spec())
    manager.items[name] = replace(manager.items[name], started_at="boot-one")
    if read_while == "running":
        assert preparer.status(backend, "bound")["ready"] is True
    manager.items[name] = replace(
        manager.items[name], running=False, status=ChatSandboxStatus.STOPPED
    )
    if read_while == "stopped":
        # Docker keeps a stopped container's last StartedAt: still boot-one.
        assert preparer.status(backend, "bound")["boot_id"] == "boot-one"
    start = manager.start

    def start_next_boot(spec, **kwargs):
        current = manager.items[spec.container_name]
        if not current.running:
            manager.items[spec.container_name] = replace(current, started_at="boot-two")
        return start(spec, **kwargs)

    manager.start = start_next_boot
    return manager, supervisor, lease, preparer


@pytest.mark.parametrize("read_while", ["stopped", "running"])
def test_a_status_read_before_a_start_does_not_make_the_new_boot_look_prepared(
    tmp_path, read_while
):
    _manager, supervisor, lease, preparer = _restarted(tmp_path, read_while=read_while)
    environment = BoundEnvironment(binding_id="bound", setup_script="install")

    result = supervisor.prepare_environment(
        "athr_source", environment, preparer, activation_owner=lease.token
    )

    # Prepared for the boot now running, not answered with the last boot's receipt.
    assert result["boot_id"] == "boot-two"
    start = [step for step in result["steps"] if step["phase"] == "start"]
    assert [step["state"] for step in start] == ["succeeded"]


def test_the_new_boot_runs_its_start_script(tmp_path):
    _manager, supervisor, lease, preparer = _restarted(tmp_path, read_while="stopped")
    started: list[str] = []

    def prepare(_backend, environment, *, cancel):
        started.append(environment.start_script)
        return {"steps": []}

    environment = BoundEnvironment(binding_id="bound", setup_script="install", start_script="serve")

    supervisor.prepare_environment(
        "athr_source",
        environment,
        SimpleNamespace(status=preparer.status, prepare=prepare),
        activation_owner=lease.token,
    )

    assert started == ["serve"]


def test_a_receipt_of_the_running_boot_is_still_answered_without_preparing(tmp_path):
    _manager, supervisor, lease, preparer = _booted(tmp_path, _installed(boot_id="boot-two"))
    prepared: list[object] = []

    def prepare(_backend, environment, *, cancel):
        prepared.append(environment)
        return {"steps": []}

    environment = BoundEnvironment(binding_id="bound", setup_script="install", start_script="serve")

    result = supervisor.prepare_environment(
        "athr_source",
        environment,
        SimpleNamespace(status=preparer.status, prepare=prepare),
        activation_owner=lease.token,
    )

    assert (result["ready"], result["boot_id"]) == (True, "boot-two")
    assert prepared == []
    # The services an earlier process of this host started may still write.
    history = supervisor.state.members["athr_source"].history
    assert history.changing == {group_history.SERVICES}


@pytest.mark.parametrize("environment", [{}, {"start_script": "serve", "skip_start": True}])
def test_an_environment_that_starts_nothing_leaves_no_services(tmp_path, environment):
    _manager, supervisor, lease, preparer = _booted(tmp_path, _installed(boot_id="boot-two"))

    supervisor.prepare_environment(
        "athr_source",
        BoundEnvironment(binding_id="bound", setup_script="install", **environment),
        SimpleNamespace(status=preparer.status, prepare=lambda *_args, **_kwargs: {"steps": []}),
        activation_owner=lease.token,
    )

    assert supervisor.state.members["athr_source"].history.changing == set()


@pytest.mark.parametrize(
    ("receipt", "inspection", "expected"),
    [
        pytest.param({}, {}, True, id="this-boot"),
        pytest.param({}, {"running": False}, False, id="stopped"),
        pytest.param({}, {"started_at": "boot-two"}, False, id="a-later-boot"),
        pytest.param({}, {"container_id": "container-new"}, False, id="another-container"),
        pytest.param({"boot_id": None}, {}, False, id="no-boot-recorded"),
    ],
)
def test_a_receipt_prepares_only_the_running_boot_it_names(receipt, inspection, expected):
    running = {"running": True, "container_id": "container-shared", "started_at": "boot-one"}
    seen = SimpleNamespace(**{**running, **inspection})

    assert prepared_in(_installed(**receipt), seen) is expected


@pytest.mark.parametrize("running", [True, False], ids=["prepared-boot", "start-first"])
def test_environment_preparation_reads_docker_outside_the_supervisor_lock(monkeypatch, running):
    """Preparation inspects the container and reads its receipt without the lock."""
    manager = _Manager()
    name = _spec().container_name
    manager.items[name] = replace(
        manager._inspection(_spec(), running=running), started_at="boot-one"
    )
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    supervisor.register_manifest(other, [replace(_members()[0], thread_id=other.thread_id)])
    inspect = manager.inspect
    locked_inspections: list[str] = []

    def observed_inspect(name):
        if supervisor.state.lock._is_owned():
            locked_inspections.append(name)
        return inspect(name)

    monkeypatch.setattr(manager, "inspect", observed_inspect)
    entered = threading.Event()
    release = threading.Event()
    ready = {"ready": True, "container_id": "container-shared", "boot_id": "boot-one"}

    def receipt(backend, binding_id):
        # EnvironmentPreparation.status inspects the container on a cache miss.
        backend.manager.inspect(backend.spec.container_name)
        entered.set()
        assert release.wait(timeout=_HELD_S)
        return {"binding_id": binding_id, **ready}

    preparer = SimpleNamespace(status=receipt)
    environment = BoundEnvironment(binding_id="binding-1")
    preparing, outcome = _in_thread(
        lambda: supervisor.prepare_environment("athr_source", environment, preparer)
    )
    try:
        assert entered.wait(timeout=30)
        status_thread, status_outcome = _in_thread(lambda: supervisor.status(other.thread_id))
        status_thread.join(timeout=_UNBLOCKED_S)
        assert not status_thread.is_alive(), "preparation held the supervisor-wide lock"
    finally:
        release.set()
        preparing.join(timeout=30)

    assert not preparing.is_alive()
    assert outcome == {"value": {"binding_id": "binding-1", **ready}}
    assert "error" not in status_outcome
    assert locked_inspections == []


def _held_inspections(manager, monkeypatch, name: str):
    """Docker, whose first inspection of ``name`` shows it as it is now, but only once allowed."""
    asked, allowed = threading.Event(), threading.Event()
    inspections: list[str] = []
    inspect = manager.inspect

    def held(asked_for):
        inspections.append(asked_for)
        shown = inspect(asked_for)
        if asked_for == name and not asked.is_set():
            asked.set()
            assert allowed.wait(_HELD_S)
        return shown

    monkeypatch.setattr(manager, "inspect", held)
    return asked, allowed, inspections


def test_a_container_docker_gives_no_answer_for_holds_up_only_its_own_readers(
    tmp_path, monkeypatch
):
    manager, _supervisor, _lease, preparer = _booted(tmp_path, _installed(boot_id="boot-two"))
    name = _spec().container_name
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    manager.items[other.container_name] = replace(
        manager.items[name], container_id="container-other"
    )
    asked, allowed, inspections = _held_inspections(manager, monkeypatch, name)

    def read(spec):
        return preparer.status(SimpleNamespace(manager=manager, spec=spec), "bound")

    with ThreadPoolExecutor(max_workers=5) as pool:
        try:
            readers = [pool.submit(read, _spec())]
            assert asked.wait(_UNBLOCKED_S)
            readers += [pool.submit(read, _spec()) for _ in range(3)]
            # A turn with an environment reads the same status before it starts.
            assert pool.submit(read, other).result(timeout=_UNBLOCKED_S) == {"ready": False}
            assert not any(reader.done() for reader in readers)
        finally:
            allowed.set()
        assert [reader.result(timeout=_UNBLOCKED_S)["ready"] for reader in readers] == [True] * 4

    assert inspections == [name, other.container_name]


def test_a_late_answer_does_not_replace_what_a_preparation_saw_after_it_was_asked(
    tmp_path, monkeypatch
):
    manager, _supervisor, _lease, preparer = _booted(tmp_path, _installed())
    name = _spec().container_name
    backend = SimpleNamespace(manager=manager, spec=_spec())
    manager.items[name] = replace(manager.items[name], started_at="boot-one")
    asked, allowed, _inspections = _held_inspections(manager, monkeypatch, name)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            reader = pool.submit(preparer.status, backend, "bound")
            assert asked.wait(_UNBLOCKED_S)
            manager.items[name] = replace(manager.items[name], started_at="boot-two")
            preparer.prepare(backend, BoundEnvironment(binding_id="bound", setup_script="install"))
        finally:
            allowed.set()
        answer = reader.result(timeout=_UNBLOCKED_S)

    assert (answer["boot_id"], answer["ready"]) == ("boot-two", True)
    assert preparer.status(backend, "bound")["ready"] is True


def test_a_failed_inspection_is_told_to_its_readers_and_asked_again(tmp_path):
    manager, _supervisor, _lease, preparer = _booted(tmp_path, _installed(boot_id="boot-two"))
    backend = SimpleNamespace(manager=manager, spec=_spec())
    inspect = manager.inspect
    manager.inspect = _raises(SandboxError("docker command timed out"))
    with pytest.raises(SandboxError, match="timed out"):
        preparer.status(backend, "bound")
    manager.inspect = inspect

    assert preparer.status(backend, "bound")["ready"] is True


def _raises(error: Exception):
    def call(*_args, **_kwargs):
        raise error

    return call
