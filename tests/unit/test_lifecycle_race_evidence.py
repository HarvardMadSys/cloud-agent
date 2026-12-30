"""Regression tests for lifecycle races the A2 spec could not rule out (§4.4, §8)."""

from __future__ import annotations

import contextlib
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING

from tests.support.archive_policy import hooked_supervisor
from tests.unit.test_shared_session_supervisor import (
    SessionLeaseLost,
    _Manager,
    _members,
    _spec,
)

from cloud_agent_shared.environment import BoundEnvironment

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

_WAIT_S = 5.0


class InvariantBroken(AssertionError):
    """The invariant under test does not hold in the reached state."""


class _RaceManager(_Manager):
    """Hold one stop, and one inspect on one thread, until the test lets each go."""

    def __init__(self) -> None:
        super().__init__()
        self.hold_next_stop = False
        self.stop_entered = threading.Event()
        self.stop_release = threading.Event()
        self.inspect_thread: threading.Thread | None = None
        self.inspect_entered = threading.Event()
        self.inspect_release = threading.Event()

    def stop(self, spec, **kwargs):
        if self.hold_next_stop:
            self.hold_next_stop = False
            self.stop_entered.set()
            assert self.stop_release.wait(timeout=_WAIT_S)
        return super().stop(spec, **kwargs)

    def inspect(self, container_name):
        if self.inspect_thread is threading.current_thread():
            self.inspect_thread = None
            self.inspect_entered.set()
            assert self.inspect_release.wait(timeout=_WAIT_S)
        return super().inspect(container_name)


class _ThawingManager(_Manager):
    """Accept the preparation thaw's census option the core fake does not take."""

    def thaw_shared_writers(self, spec, *, require_exact_census: bool = True, **kwargs):
        del require_exact_census
        return super().thaw_shared_writers(spec, **kwargs)


def _supervisor(manager: _Manager, archives: str) -> SharedChatSessionSupervisor:
    if archives == "disabled":
        return hooked_supervisor(manager)
    # Final archives on, every hook succeeding: the competing stop finishes
    # its final archive and clears ``stop_archive_pending``.
    return hooked_supervisor(
        manager,
        prepare_final=lambda *_args: None,
        stopped=lambda *_args: None,
    )


def test_a_group_found_running_is_never_labelled_at_or_below_its_sealed_checkpoint() -> None:
    """U3: while the group runs, ``start_seq`` is ``None`` or above ``sealed_seq``."""
    manager = _Manager()
    labels: list[int | None] = []
    supervisor = hooked_supervisor(
        manager,
        stopped=lambda _spec, *_args, start_seq: labels.append(start_seq),
        checkpoint_seq=lambda _spec, _inspection: 5,
    )
    # Found going after the restart: registered from the running container.
    supervisor.register_manifest(_spec(), _members())
    group = supervisor.state.members["athr_source"]
    assert manager.items[_spec().container_name].running
    assert group.life.run.sealed_seq == 5
    assert group.life.run.start_seq is None

    token, _ = supervisor.operation_opened("athr_source", start_seq=3)
    running_label = group.life.run.start_seq
    supervisor.operation_closed("athr_source", token)
    assert supervisor.stop_if_idle("athr_source", generation=1)
    # Before the fix the stop's checkpoint named 3 (fail-closed: the control
    # plane's counter is at least 6, and a receipt covers the group only when
    # it names the counter). The late request is no longer counted, so the
    # checkpoint names no fence.
    assert labels in ([3], [None])

    if running_label is not None and running_label <= group.life.run.sealed_seq:
        raise InvariantBroken(
            f"a running group was labelled {running_label}, at or below the "
            f"sealed checkpoint fence {group.life.run.sealed_seq}"
        )


def test_a_stopped_group_is_never_started_again_under_its_checkpointed_label() -> None:
    """A run started after a stop never carries the label that stop's checkpoint names."""
    manager = _ThawingManager()
    labels: list[int | None] = []
    supervisor = hooked_supervisor(
        manager,
        stopped=lambda _spec, *_args, start_seq: labels.append(start_seq),
    )
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        start_seq=4,
    )
    assert supervisor.stop_if_idle("athr_source", generation=1, reason="orphaned_attempt")
    assert labels == [4]
    name = _spec().container_name
    assert manager.items[name].running is False

    not_ready = {"binding_id": "bound", "container_id": "container-shared", "ready": False}
    scripts_run: list[str] = []
    preparer = SimpleNamespace(
        status=lambda _backend, _binding_id: not_ready,
        prepare=lambda _backend, environment, cancel: (
            scripts_run.append(environment.setup_script) or {"ready": True}
        ),
    )
    environment = BoundEnvironment(binding_id="bound", setup_script="install")
    with contextlib.suppress(SessionLeaseLost):
        supervisor.prepare_environment(
            "athr_source", environment, preparer, activation_owner=lease.token
        )

    label = supervisor.state.groups["asbx_shared"].life.run.start_seq
    if manager.items[name].running and label in labels:
        raise InvariantBroken(
            f"the stopped group was started again under label {label}, which its "
            f"last stop's checkpoint already names; scripts run for the stale "
            f"activation: {scripts_run}"
        )
