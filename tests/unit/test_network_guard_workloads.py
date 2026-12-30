"""Network-guard coverage for disposable and concurrently stopping workloads."""

from __future__ import annotations

import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.group_lifecycle import set_flags
from tests.unit.test_chat_group_network import _world
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec

from cloud_agent_host.container.chat_sandbox_models import CHAT_PROBE_LABEL
from cloud_agent_host.container.docker_engine import DockerTimedOut
from cloud_agent_host.container.exact_container import INSPECT_TIMEOUT_S
from cloud_agent_host.container.sandbox_files import ARCHIVE_TIMEOUT_PER_GIB_S
from cloud_agent_host.environment.environment_run import environment_run_spec
from cloud_agent_host.supervisor import guarded_workloads
from cloud_agent_host.supervisor.guarded_workloads import (
    IDENTIFIED_INSPECT_S,
    UNREAD_STOP_S,
    running_guarded_workloads,
)
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY


class _RecordingManager(_Manager):
    def __init__(self) -> None:
        super().__init__()
        self.exact_stops: list[tuple[str, str | None, bool]] = []

    def stop(self, spec, *, expected_container_id=None, release_networks=True):
        self.exact_stops.append((spec.sandbox_id, expected_container_id, release_networks))
        return super().stop(
            spec,
            expected_container_id=expected_container_id,
            release_networks=release_networks,
        )


def test_guard_discovery_includes_an_environment_run(monkeypatch) -> None:
    manager, docker, _guard = _world(monkeypatch)
    spec = environment_run_spec("run-1", 3, "sha256:image-pinned")
    docker.add_sandbox(spec, running=True)

    def run(argv, **kwargs):
        if argv[1:3] == ["container", "ls"]:
            return SimpleNamespace(
                returncode=0,
                stdout="sandbox-container\t",
                stderr="",
            )
        return docker(argv, **kwargs)

    monkeypatch.setattr(manager.exact, "run", run)
    inventory = running_guarded_workloads(manager)

    assert inventory.complete is True
    assert inventory.unresolved_container_ids == ()
    assert inventory.workloads[0].inspection.labels["hybridinference.environment-test"] == "run-1"


def test_guard_discovery_ignores_a_networkless_qualification_probe() -> None:
    manager = _RecordingManager()
    probe = replace(_spec(), labels={CHAT_PROBE_LABEL: "1"})
    manager.exact.run = lambda *_args, **_kwargs: SimpleNamespace(  # type: ignore[method-assign]
        returncode=0, stdout=f"{probe.container_name}\t1"
    )

    def unexpected_inspect(*_args, **_kwargs):
        raise AssertionError("qualification probe must not be inspected")

    manager.inspect = unexpected_inspect  # type: ignore[method-assign]

    inventory = running_guarded_workloads(manager)

    assert inventory.workloads == ()


def test_malformed_owned_workload_is_stopped_without_hiding_valid_workloads() -> None:
    manager = _RecordingManager()
    good = _spec()
    manager.items[good.container_name] = manager._inspection(good)
    listed = manager.exact.run
    inspect = manager.inspect
    raw_stops: list[str] = []
    malformed_running = True

    def list_with_malformed(argv, **kwargs):
        nonlocal malformed_running
        if argv[1:3] == ["container", "ls"]:
            return SimpleNamespace(
                returncode=0,
                stdout=("malformed-container\t\n" if malformed_running else "")
                + f"{good.container_name}\t",
                stderr="",
            )
        if argv[1] == "stop":
            raw_stops.append(argv[-1])
            malformed_running = False
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return listed(argv, **kwargs)

    def inspect_one(container_id, **_kwargs):
        if container_id == "malformed-container":
            raise SandboxError("Docker returned an invalid inspection")
        return inspect(container_id)

    manager.exact.run = list_with_malformed  # type: ignore[method-assign]
    manager.inspect = inspect_one  # type: ignore[method-assign]
    manager.host_rule_failures = 2

    assert hooked_supervisor(manager).guard_network().stopped == []

    assert raw_stops == ["malformed-container"]
    assert manager.host_rule_checks == 2
    assert manager.host_rule_renewals == 0
    # A chat's stop keeps its network, which marks the final archive it still owes.
    assert manager.exact_stops == [(good.sandbox_id, "container-shared", False)]


def test_exact_stop_follows_a_renamed_original_not_its_name_replacement(monkeypatch) -> None:
    manager, docker, _guard = _world(monkeypatch)
    spec = _spec()
    original = docker.add_sandbox(spec, running=True)
    original["Name"] = "/renamed-original"
    replacement = docker.add_container(
        "replacement-container",
        name=spec.container_name,
        running=True,
        labels=original["labels"],
        image=original["image"],
    )

    stopped = manager.stop(spec, expected_container_id=original["Id"], release_networks=False)

    assert stopped.container_id == original["Id"]
    assert original["running"] is False
    assert replacement["running"] is True


def test_environment_run_only_host_is_checked_and_exact_stopped() -> None:
    manager = _RecordingManager()
    spec = environment_run_spec("run-1", 7, "sha256:image")
    inspection = replace(
        manager._inspection(spec),
        container_id="environment-container",
    )
    manager.items[spec.container_name] = inspection
    supervisor = hooked_supervisor(manager)
    manager.host_rule_failures = 2

    assert supervisor.guard_network().stopped == []

    assert manager.host_rule_running == [[spec], [spec]]
    assert manager.exact_stops == [(spec.sandbox_id, "environment-container", True)]
    stopped = manager.items[spec.container_name]
    assert stopped.running is False
    assert stopped.networks == ()


def test_structurally_invalid_host_rule_readback_stops_the_workload() -> None:
    manager = _RecordingManager()
    spec = environment_run_spec("run-1", 7, "sha256:image")
    inspection = replace(
        manager._inspection(spec),
        container_id="environment-container",
    )
    manager.items[spec.container_name] = inspection
    checks = 0

    def invalid_readback(_running) -> None:
        nonlocal checks
        checks += 1
        raise KeyError("nftables JSON has no table")

    manager.verify_host_rules = invalid_readback  # type: ignore[method-assign]

    assert hooked_supervisor(manager).guard_network().stopped == []

    assert checks == 2
    assert manager.exact_stops == [(spec.sandbox_id, "environment-container", True)]
    assert manager.items[spec.container_name].running is False


def test_failed_structured_stop_falls_back_to_the_raw_exact_id() -> None:
    manager = _RecordingManager()
    spec = environment_run_spec("run-1", 7, "sha256:image")
    inspection = replace(
        manager._inspection(spec),
        container_id="environment-container",
    )
    manager.items[spec.container_name] = inspection
    listed = manager.exact.run
    raw_stops: list[str] = []

    def run(argv, **kwargs):
        if argv[1] == "stop":
            raw_stops.append(argv[-1])
            manager.items[spec.container_name] = replace(inspection, running=False)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return listed(argv, **kwargs)

    def invalid_structured_stop(
        stopped_spec,
        *,
        expected_container_id=None,
        release_networks=True,
    ):
        manager.exact_stops.append(
            (stopped_spec.sandbox_id, expected_container_id, release_networks)
        )
        raise AttributeError("Docker inspection has no State")

    manager.exact.run = run  # type: ignore[method-assign]
    manager.stop = invalid_structured_stop  # type: ignore[method-assign]
    manager.host_rule_failures = 2

    assert hooked_supervisor(manager).guard_network().stopped == []

    assert manager.exact_stops == [(spec.sandbox_id, "environment-container", True)]
    assert raw_stops == ["environment-container"]
    assert manager.items[spec.container_name].running is False


def test_unavailable_workload_inventory_requires_fresh_rule_check() -> None:
    manager = _RecordingManager()

    manager.exact.run = lambda *_args, **_kwargs: SimpleNamespace(returncode=1, stdout="")  # type: ignore[method-assign]
    supervisor = hooked_supervisor(manager)

    assert supervisor.guard_network().stopped == []

    assert manager.host_rule_checks == 1
    assert manager.host_rule_renewals == 0
    assert manager.exact_stops == []


def test_unavailable_inventory_and_failed_rule_check_stops_starting_group() -> None:
    manager = _RecordingManager()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    group = supervisor.state.groups[_spec().sandbox_id]
    group.inspection = replace(group.inspection, running=False)
    set_flags(group, starting=True)
    manager.exact.run = lambda *_args, **_kwargs: SimpleNamespace(returncode=1, stdout="")  # type: ignore[method-assign]
    manager.host_rule_failures = 2

    assert supervisor.guard_network().stopped == []

    assert manager.host_rule_checks == 2
    assert manager.host_rule_renewals == 0
    assert manager.exact_stops == [(_spec().sandbox_id, "container-shared", False)]
    assert manager.items[_spec().container_name].running is False


def test_failed_malformed_stop_and_rule_check_exact_stops_known_id() -> None:
    manager = _RecordingManager()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    listed = manager.exact.run
    raw_stops: list[str] = []

    def run(argv, **kwargs):
        if argv[1:3] == ["container", "ls"]:
            return SimpleNamespace(returncode=0, stdout="container-shared\t", stderr="")
        if argv[1] == "stop":
            raw_stops.append(argv[-1])
            if len(raw_stops) == 1:
                return SimpleNamespace(returncode=1, stdout="", stderr="stop failed")
            manager.items[_spec().container_name] = replace(
                manager.items[_spec().container_name], running=False
            )
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return listed(argv, **kwargs)

    def invalid_inspection(_container_id, **_kwargs):
        raise AttributeError("Docker inspection has no State")

    manager.exact.run = run  # type: ignore[method-assign]
    manager.inspect = invalid_inspection  # type: ignore[method-assign]

    def invalid_exact_stop(spec, *, expected_container_id=None, release_networks=True):
        manager.exact_stops.append((spec.sandbox_id, expected_container_id, release_networks))
        raise SandboxError("Docker returned an invalid inspection")

    manager.stop = invalid_exact_stop  # type: ignore[method-assign]
    manager.host_rule_failures = 2

    assert supervisor.guard_network().stopped == []

    assert raw_stops == ["container-shared"] * 3
    assert manager.host_rule_checks == 2
    assert manager.exact_stops == [(_spec().sandbox_id, "container-shared", False)]
    assert manager.items[_spec().container_name].running is False


def test_post_failure_rescan_stops_a_same_name_replacement_too(caplog) -> None:
    manager = _RecordingManager()
    spec = environment_run_spec("run-1", 7, "sha256:image")
    original = replace(manager._inspection(spec), container_id="original-container")
    manager.items[spec.container_name] = original
    verify = manager.verify_host_rules

    def replace_after_check(running) -> None:
        try:
            verify(running)
        finally:
            if manager.host_rule_checks == 2:
                manager.items[spec.container_name] = replace(
                    original, container_id="replacement-container"
                )

    manager.verify_host_rules = replace_after_check  # type: ignore[method-assign]
    manager.host_rule_failures = 2
    supervisor = hooked_supervisor(manager)

    assert supervisor.guard_network().stopped == []

    current = manager.items[spec.container_name]
    assert current.container_id == "replacement-container"
    assert current.running is False
    assert manager.exact_stops == [
        (spec.sandbox_id, "original-container", True),
        (spec.sandbox_id, "replacement-container", True),
    ]
    assert any(
        getattr(record, "event", None) == "sandbox_network_exact_stop_failed"
        for record in caplog.records
    )


def test_post_failure_rescan_stops_a_new_environment_run() -> None:
    manager = _RecordingManager()
    first = environment_run_spec("run-1", 7, "sha256:image")
    second = environment_run_spec("run-2", 8, "sha256:image")
    first_inspection = replace(manager._inspection(first), container_id="environment-container-1")
    second_inspection = replace(manager._inspection(second), container_id="environment-container-2")
    manager.items[first.container_name] = first_inspection
    second_check = threading.Event()
    finish_check = threading.Event()
    errors: list[BaseException] = []
    verify = manager.verify_host_rules

    def pause_second_check(running) -> None:
        try:
            verify(running)
        finally:
            if manager.host_rule_checks == 2:
                second_check.set()
                assert finish_check.wait(timeout=60)

    manager.verify_host_rules = pause_second_check  # type: ignore[method-assign]
    manager.host_rule_failures = 2
    supervisor = hooked_supervisor(manager)

    def guard() -> None:
        try:
            supervisor.guard_network()
        except BaseException as exc:
            errors.append(exc)

    guarding = threading.Thread(target=guard)
    guarding.start()
    assert second_check.wait(timeout=30)
    manager.items[second.container_name] = second_inspection
    finish_check.set()
    guarding.join(timeout=30)

    assert not guarding.is_alive()
    assert errors == []
    assert manager.items[first.container_name].running is False
    assert manager.items[second.container_name].running is False
    assert manager.exact_stops == [
        (first.sandbox_id, first_inspection.container_id, True),
        (second.sandbox_id, second_inspection.container_id, True),
    ]


def test_guard_exact_stops_a_stopping_group_then_its_archive_finishes() -> None:
    manager = _RecordingManager()
    prepare_entered = threading.Event()
    finish_prepare = threading.Event()
    archived: list[tuple[bool, tuple[str, ...]]] = []

    def prepare(_spec, inspection) -> None:
        assert inspection.running is True
        prepare_entered.set()
        assert finish_prepare.wait(timeout=60)

    supervisor = hooked_supervisor(
        manager,
        prepare_final=prepare,
        stopped=lambda _spec, inspection, _members: archived.append(
            (inspection.running, inspection.networks)
        ),
    )
    supervisor.register_manifest(_spec(), _members())
    supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )
    errors: list[BaseException] = []

    def stop_group() -> None:
        try:
            supervisor.stop_if_idle(
                "athr_source",
                generation=_spec().generation,
                reason="unguarded",
            )
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    stopping = threading.Thread(target=stop_group)
    stopping.start()
    assert prepare_entered.wait(timeout=30)
    assert supervisor.state.members["athr_source"].life.stop is not None

    manager.host_rule_failures = 2
    try:
        assert supervisor.guard_network().stopped == []
        current = manager.items[_spec().container_name]
        assert current.running is False
        assert current.networks == ("agent-net",)
        assert manager.exact_stops[0] == (
            _spec().sandbox_id,
            "container-shared",
            False,
        )
    finally:
        finish_prepare.set()
        stopping.join(timeout=30)

    assert not stopping.is_alive()
    assert errors == []
    assert archived == [(False, ("agent-net",))]
    assert manager.items[_spec().container_name].networks == ()


class _LockedManager(_RecordingManager):
    """One running sandbox, and what Docker says when asked to list, inspect or stop it."""

    def __init__(self) -> None:
        super().__init__()
        self.spec = _spec()
        self.items[self.spec.container_name] = self._inspection(self.spec)
        self.listed: str | None = "container-shared"
        #: What an inspection raises instead of answering.
        self.trouble: Exception | None = None
        self.inspect_timeouts: list[float] = []
        self.raw_stops: list[str] = []
        self.raw_stop_works = True
        self.unproven = False

    def run(self, argv, **_kwargs):
        if argv[1] == "stop":
            self.raw_stops.append(argv[-1])
            return SimpleNamespace(returncode=0 if self.raw_stop_works else 1, stdout="", stderr="")
        return SimpleNamespace(
            returncode=1 if self.listed is None else 0,
            stdout=f"{self.listed}\t" if self.listed else "",
            stderr="",
        )

    def inspect(self, container_name, **kwargs):
        if "timeout" in kwargs:
            self.inspect_timeouts.append(kwargs["timeout"])
        if self.trouble is not None:
            raise self.trouble
        return self.items[self.spec.container_name]

    def guest_unproven(self, _container_id):
        return self.unproven


_TIMED_OUT = DockerTimedOut("Docker lifecycle command failed: timed out")


def _locked_after_a_pass() -> tuple[_LockedManager, object]:
    """A sandbox one pass identified, whose inspections time out from now on."""
    manager = _LockedManager()
    supervisor = hooked_supervisor(manager)
    assert supervisor.guard_network().unproven is None
    manager.trouble = _TIMED_OUT
    return manager, supervisor


def test_an_identified_sandbox_keeps_running_and_guarded_while_a_copy_locks_it() -> None:
    manager, supervisor = _locked_after_a_pass()

    for _pass in range(5):
        assert supervisor.guard_network().unproven is None

    assert manager.raw_stops == []
    assert manager.exact_stops == []
    assert manager.host_rule_running == [[manager.spec]] * 6
    # Only the first pass, which knew nothing of it, waits as long as any other inspection.
    assert manager.inspect_timeouts == [INSPECT_TIMEOUT_S] + [IDENTIFIED_INSPECT_S] * 5


def _answers_with_an_error(manager, _supervisor) -> None:
    manager.trouble = SandboxError("Docker returned an invalid inspection")


def _start_not_proven(manager, _supervisor) -> None:
    manager.unproven = True


def _replaced(manager, _supervisor) -> None:
    manager.listed = "replacement"


def _gone_for_one_pass(manager, supervisor) -> None:
    manager.listed = ""
    supervisor.guard_network()
    manager.listed = "container-shared"


@pytest.mark.parametrize(
    ("change", "stopped", "error"),
    [
        (_answers_with_an_error, "container-shared", "SandboxError"),
        (_start_not_proven, "container-shared", "DockerTimedOut"),
        (_replaced, "replacement", "DockerTimedOut"),
        (_gone_for_one_pass, "container-shared", "DockerTimedOut"),
    ],
)
def test_any_other_sandbox_that_cannot_be_identified_is_stopped_and_logged(
    caplog, change, stopped, error
) -> None:
    manager, supervisor = _locked_after_a_pass()
    change(manager, supervisor)

    supervisor.guard_network()

    assert manager.raw_stops == [stopped]
    [record] = [
        entry
        for entry in caplog.records
        if getattr(entry, "event", None) == "sandbox_network_unidentified_stop"
    ]
    assert (record.container_id, record.error_type) == (stopped[:12], error)
    assert record.detail == str(manager.trouble)


def test_a_failed_listing_does_not_forget_the_identified_sandboxes() -> None:
    manager, supervisor = _locked_after_a_pass()
    manager.listed = None
    assert supervisor.guard_network().unproven == "running_sandboxes"
    manager.listed = "container-shared"

    assert supervisor.guard_network().unproven is None

    assert manager.raw_stops == []
    assert manager.host_rule_running[-1] == [manager.spec]


def test_a_sandbox_whose_stop_failed_is_stopped_again_though_it_only_times_out() -> None:
    manager, supervisor = _locked_after_a_pass()
    # As after its start: only the failed stop keeps this from identifying it again.
    manager.container = lambda _container_id: manager.items[manager.spec.container_name]
    manager.trouble = SandboxError("Docker returned an invalid inspection")
    manager.raw_stop_works = False
    supervisor.guard_network()
    manager.trouble = _TIMED_OUT

    supervisor.guard_network()

    assert manager.raw_stops == ["container-shared"] * 2


def test_a_sandbox_unread_for_longer_than_any_copy_is_stopped(monkeypatch) -> None:
    now = 1000.0
    monkeypatch.setattr(guarded_workloads, "time", SimpleNamespace(monotonic=lambda: now))
    manager, supervisor = _locked_after_a_pass()
    supervisor.guard_network()
    now += UNREAD_STOP_S - 1
    supervisor.guard_network()
    assert manager.raw_stops == []

    # One answer starts the time again.
    manager.trouble = None
    supervisor.guard_network()
    manager.trouble = _TIMED_OUT
    now += 1
    supervisor.guard_network()
    assert manager.raw_stops == []

    now += UNREAD_STOP_S
    supervisor.guard_network()
    assert manager.raw_stops == ["container-shared"]


def test_the_longest_copy_the_settings_allow_ends_before_an_unread_sandbox_is_stopped() -> None:
    largest_mib = max(
        HOST_SETTINGS_BY_KEY[key].maximum
        for key in ("source_import_max_mib", "workspace_download_max_mib")
    )

    assert largest_mib / 1024 * ARCHIVE_TIMEOUT_PER_GIB_S < UNREAD_STOP_S


def test_failed_host_rules_stop_an_unread_sandbox_before_anything_inspects_it_again() -> None:
    manager, supervisor = _locked_after_a_pass()
    asked_before_stop: list[int] = []
    run = manager.run

    def noting(argv, **kwargs):
        if argv[1] == "stop":
            asked_before_stop.append(len(manager.inspect_timeouts))
        return run(argv, **kwargs)

    manager.run = noting  # type: ignore[method-assign]
    manager.host_rule_failures = 2

    assert supervisor.guard_network().unproven == "host_rules"

    # The first pass and this one asked once each; the second discovery comes after the stop.
    assert asked_before_stop[0] == 2
    assert manager.raw_stops[0] == "container-shared"
    assert manager.exact_stops == [(manager.spec.sandbox_id, "container-shared", False)]


@pytest.mark.parametrize("proven", [True, False])
def test_before_the_first_pass_only_a_proven_start_identifies_a_locked_sandbox(
    monkeypatch, proven
) -> None:
    manager, docker, _guard = _world(monkeypatch)
    spec = _spec()
    docker.add_sandbox(spec, running=True)
    if proven:
        manager.exact.record_proof(spec, manager.exact.require(spec))
    stops: list[str] = []

    def run(argv, **_kwargs):
        if argv[1:3] == ["container", "ls"]:
            return SimpleNamespace(returncode=0, stdout="sandbox-container\t", stderr="")
        if argv[1] == "stop":
            stops.append(argv[-1])
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise _TIMED_OUT

    monkeypatch.setattr(manager.exact, "run", run)

    inventory = running_guarded_workloads(manager)

    assert [workload.spec for workload in inventory.workloads] == ([spec] if proven else [])
    assert stops == ([] if proven else ["sandbox-container"])
