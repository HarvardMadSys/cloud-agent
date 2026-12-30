"""Focused lifecycle tests for retained-sandbox archive orchestration."""

from __future__ import annotations

import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from cloud_agent_host.archive.sandbox_archive_s3 import (
    SandboxArchiveS3Uploader,
    archive_destination,
)
from cloud_agent_host.archive.sandbox_archives import (
    SandboxArchiveService,
)
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxManager,
    ChatSandboxSpec,
    ChatSandboxStatus,
)
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.sandbox_archive_settings import (
    SandboxArchivePolicy,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.archive.sandbox_capture_gate import CaptureWaiter

_ACCOUNT = "123456789012"
_REGION = "us-east-1"
_KMS_KEY = "arn:aws:kms:us-east-1:123456789012:key/12345678-1234-1234-1234-123456789abc"
_NAMESPACE = "host-pool-east"
_CONTAINER_ID = "container-exact-123"


def _config() -> SandboxArchivePolicy:
    return archive_destination(
        SandboxArchivePolicy(
            enabled=True,
            region=_REGION,
            kms_key_arn=_KMS_KEY,
            expected_bucket_owner=_ACCOUNT,
        )
    )


def _spec() -> ChatSandboxSpec:
    return ChatSandboxSpec(
        thread_id="thread-origin",
        sandbox_id="sandbox-123",
        generation=7,
        runtime_id="codex",
        runtime_version="1.2.3",
        sandbox_image_digest="sha256:image",
    )


def _inspection(spec: ChatSandboxSpec, *, running: bool) -> ChatSandboxInspection:
    return ChatSandboxInspection(
        container_id=_CONTAINER_ID,
        name=spec.container_name,
        status=ChatSandboxStatus.RUNNING if running else ChatSandboxStatus.STOPPED,
        running=running,
        image="sha256:image",
        labels=spec.docker_labels(),
        mounts=(),
        networks=("sandbox-network",),
        sandbox_runtime="io.containerd.kata.v2",
    )


def _members() -> tuple[SharedMemberManifest, ...]:
    # Deliberately unsorted: the service should make manifest output stable.
    return (
        SharedMemberManifest(
            thread_id="thread-z",
            native_session_id="native-z",
            context_status="live",
        ),
        SharedMemberManifest(thread_id="thread-a"),
    )


class _Manager:
    def __init__(self, spec: ChatSandboxSpec, *, running: bool) -> None:
        self.current = _inspection(spec, running=running)

    def inspect(self, container_name: str) -> ChatSandboxInspection | None:
        return self.current if container_name == self.current.name else None


class _Uploader:
    def __init__(self, config: SandboxArchivePolicy) -> None:
        self.config = config
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1


def _zero_clock() -> float:
    return 0.0


class _ContendedSlot(CaptureGate):
    """The one capture slot, saying when a capture has to wait for it."""

    def __init__(self) -> None:
        super().__init__(1)
        self.contended = threading.Event()
        self.urgent: list[bool] = []

    def acquire(
        self, *, timeout: float | None = None, urgent: bool = False, **options: Any
    ) -> CaptureWaiter | None:
        self.urgent.append(urgent)
        slot = super().acquire(timeout=0, urgent=urgent, **options)
        if slot is not None:
            return slot
        self.contended.set()
        return super().acquire(timeout=timeout, urgent=urgent, **options)


def _service(
    manager: _Manager,
    uploader: _Uploader,
    *,
    capture: _Capture | None,
    capture_slots: CaptureGate | None = None,
    operation_timeout_s: float = 12 * 60,
    clock: Callable[[], float] = _zero_clock,
) -> SandboxArchiveService:
    return SandboxArchiveService(
        cast("ChatSandboxManager", manager),
        uploader=cast("SandboxArchiveS3Uploader", uploader),
        capture_slots=capture_slots or CaptureGate(1),
        operation_timeout_s=operation_timeout_s,
        clock=clock,
        checkpoint_capture=cast("Any", capture),
    )


class _GateHolder(threading.Thread):
    """One capture holding the gate from when it is admitted until told to finish."""

    def __init__(self, gate: CaptureGate, name: str, *, urgent: bool, order: list[str]) -> None:
        super().__init__(name=name, daemon=True)
        self.gate, self.urgent, self.order = gate, urgent, order
        self.holding = threading.Event()
        self.finish = threading.Event()

    def run(self) -> None:
        if slot := self.gate.acquire(timeout=5, urgent=self.urgent):
            self.order.append(self.name)
            self.holding.set()
            self.finish.wait(5)
            self.gate.release(slot)


def _gate_queue_is(gate: CaptureGate, count: int) -> None:
    deadline = time.monotonic() + 5
    while len(gate._waiting) != count:
        assert time.monotonic() < deadline, "the captures never queued"
        time.sleep(0.001)


def _hold_gate(gate: CaptureGate, name: str, *, urgent: bool, order: list[str]) -> _GateHolder:
    capture = _GateHolder(gate, name, urgent=urgent, order=order)
    capture.start()
    return capture


def test_an_urgent_capture_goes_first_but_overtakes_a_waiting_one_at_most_twice() -> None:
    gate = CaptureGate(1)
    order: list[str] = []
    held = gate.acquire(timeout=1)
    assert held is not None
    background = _hold_gate(gate, "background", urgent=False, order=order)
    _gate_queue_is(gate, 1)
    first = _hold_gate(gate, "first", urgent=True, order=order)
    _gate_queue_is(gate, 2)

    gate.release(held)
    assert first.holding.wait(5)
    second = _hold_gate(gate, "second", urgent=True, order=order)
    _gate_queue_is(gate, 2)
    third = _hold_gate(gate, "third", urgent=True, order=order)
    _gate_queue_is(gate, 3)
    first.finish.set()
    assert second.holding.wait(5)
    second.finish.set()
    assert background.holding.wait(5), "overtaken twice, the background one goes next"
    background.finish.set()
    assert third.holding.wait(5)
    third.finish.set()
    for capture in (background, first, second, third):
        capture.join(5)

    assert order == ["first", "second", "background", "third"]


def test_the_capture_gate_is_a_bounded_semaphore_otherwise() -> None:
    gate = CaptureGate(1)
    slot = gate.acquire(timeout=0)
    assert slot is not None
    assert not gate.acquire(timeout=0)
    assert not gate.acquire(timeout=0.01, urgent=True)
    assert gate._waiting == [], "a wait that ended leaves nothing queued"
    gate.release(slot)
    with pytest.raises(ValueError, match="released too many times"):
        gate.release(slot)
    assert gate.acquire(timeout=0, urgent=True)


def test_a_capture_nobody_waits_for_is_told_when_another_comes() -> None:
    gate, told = CaptureGate(1), []
    slot = gate.acquire(timeout=0, gives_way=lambda: told.append("gives way"))
    assert slot is not None and told == []
    waiting = threading.Thread(target=lambda: gate.release(gate.acquire(timeout=5)))
    waiting.start()
    deadline = time.monotonic() + 5
    while not told and time.monotonic() < deadline:
        time.sleep(0.005)
    assert told == ["gives way"]
    gate.release(slot)
    waiting.join(5)
    # One that had given its slot back is told nothing.
    assert gate.acquire(timeout=0) is not None
    assert told == ["gives way"]


def test_a_capture_that_finds_room_beside_it_ends_no_other() -> None:
    gate, told = CaptureGate(1, spool_budget_bytes=8), []
    slot = gate.acquire(timeout=0, spool_bytes=4, gives_way=lambda: told.append("gives way"))
    beside = gate.acquire(timeout=0, urgent=True, spool_bytes=4)
    assert slot is not None and beside is not None and beside.beside
    assert told == []
    # The one place beside it is taken, so the next has to wait.
    assert gate.acquire(timeout=0, urgent=True, spool_bytes=4) is None
    assert told == ["gives way"]


@pytest.mark.parametrize(
    ("same_disk", "state_room", "beside"),
    [(False, 8, True), (False, 7, False), (True, 12, True), (True, 11, False)],
)
def test_captures_are_admitted_beside_each_other_by_the_room_where_they_spool(
    same_disk: bool, state_room: int, beside: bool
) -> None:
    """A checkpoint and a restore spool in the host's state, and a deletion's archive in temporary files."""
    state = Path("/state/checkpoint-spool")

    def disk(directory: Path | None) -> tuple[int, int]:
        if same_disk or directory == state:
            return 1, state_room
        return 2, 4

    for held_in, comes_in in ((state, None), (None, state)):
        gate, told = CaptureGate(1, spool_budget_bytes=100, disk=disk), []
        sizes = {state: 8, None: 4}
        assert gate.acquire(
            timeout=0,
            spool_bytes=sizes[held_in],
            spool_dir=held_in,
            gives_way=lambda told=told: told.append("gives way"),
        )
        comes = gate.acquire(
            timeout=0, urgent=True, spool_bytes=sizes[comes_in], spool_dir=comes_in
        )
        assert (comes is not None) is beside
        assert told == ([] if beside else ["gives way"])


def test_an_urgent_capture_spools_beside_a_background_one_while_both_fit() -> None:
    gate = CaptureGate(1, spool_budget_bytes=8)
    background = gate.acquire(timeout=0, spool_bytes=4)
    assert background is not None

    first = gate.acquire(timeout=0, urgent=True, spool_bytes=4)
    assert first is not None and first.beside
    # One urgent place, and the budget is spent: anything more waits as before.
    assert gate.acquire(timeout=0, urgent=True) is None
    assert gate.acquire(timeout=0) is None

    gate.release(first)
    assert gate.acquire(timeout=0, spool_bytes=4) is None, "the shared slot is still held"
    gate.release(background)
    assert gate.acquire(timeout=0, spool_bytes=4) is not None


@pytest.mark.parametrize(
    ("budget", "urgent", "beside"),
    [
        pytest.param(7, True, False, id="the-two-would-not-fit"),
        pytest.param(8, False, False, id="background-work-never"),
    ],
)
def test_only_an_urgent_capture_whose_worst_case_fits_spools_beside(
    budget: int, urgent: bool, beside: bool
) -> None:
    gate = CaptureGate(1, spool_budget_bytes=budget)
    assert gate.acquire(timeout=0, spool_bytes=4) is not None

    assert (gate.acquire(timeout=0, urgent=urgent, spool_bytes=4) is not None) is beside


def test_two_captures_spool_together_only_while_the_disk_has_room_for_both() -> None:
    free = 8
    gate = CaptureGate(1, spool_budget_bytes=100, disk=lambda _directory: (0, free))
    # Alone, a capture is not held back: its own streams are bounded by what is free.
    background = gate.acquire(timeout=0, spool_bytes=5)
    assert background is not None

    assert gate.acquire(timeout=0, urgent=True, spool_bytes=5) is None
    free = 10
    beside = gate.acquire(timeout=0, urgent=True, spool_bytes=5)
    assert beside is not None


class _Capture:
    """The checkpoint capture, faked: each one is ``error``, or waits for ``release``."""

    def __init__(self, *, error: BaseException | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.error = error
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def spool_dir(self) -> Path:
        return Path(tempfile.gettempdir())

    def capture(
        self, spec, inspection, members, *, upload, max_bytes, deadline, start_seq=None, retry=None
    ) -> Any:
        self.calls.append(
            {
                "sandbox_id": spec.sandbox_id,
                "container_id": inspection.container_id,
                "members": members,
                "max_bytes": max_bytes,
                "deadline": deadline,
            }
        )
        self.entered.set()
        assert self.release.wait(timeout=10)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(size_bytes=1)


def _capture(service: SandboxArchiveService, inspection: ChatSandboxInspection) -> Any:
    return service.capture_checkpoint(_spec(), inspection, _members())


def test_a_checkpoint_is_taken_only_of_the_exact_stopped_container() -> None:
    manager, capture = _Manager(_spec(), running=True), _Capture()
    service = _service(manager, _Uploader(_config()), capture=capture)
    service.start()

    with pytest.raises(SandboxError, match="exact stopped container"):
        _capture(service, _inspection(_spec(), running=False))
    manager.current = _inspection(_spec(), running=False)
    with pytest.raises(SandboxError, match="identity changed"):
        _capture(service, replace(manager.current, container_id="container-replaced"))

    assert capture.calls == []
    assert service.status()["phases"]["checkpoint"] == {"pending": 0, "uploaded": 0, "failed": 2}


def test_a_checkpoint_is_stored_before_its_stop_goes_on() -> None:
    manager, capture = _Manager(_spec(), running=False), _Capture()
    service = _service(manager, _Uploader(_config()), capture=capture, operation_timeout_s=60)
    service.start()
    _capture(service, manager.current)
    service.close()

    assert capture.calls == [
        {
            "sandbox_id": _spec().sandbox_id,
            "container_id": _CONTAINER_ID,
            "members": _members(),
            "max_bytes": _config().max_archive_bytes,
            "deadline": 60,
        }
    ]
    assert service.status() == {
        "enabled": True,
        "running": False,
        "pending": 0,
        "uploaded": 1,
        "failed": 0,
        "phases": {"checkpoint": {"pending": 0, "uploaded": 1, "failed": 0}},
    }


def test_close_waits_for_the_running_capture_and_lets_no_waiting_one_begin() -> None:
    manager, capture = _Manager(_spec(), running=False), _Capture()
    capture.release.clear()
    uploader, slot = _Uploader(_config()), _ContendedSlot()
    service = _service(manager, uploader, capture=capture, capture_slots=slot)
    service.start()
    failures: list[BaseException] = []

    def captures() -> None:
        try:
            _capture(service, manager.current)
        except BaseException as exc:
            failures.append(exc)

    active = threading.Thread(target=captures, name="active-checkpoint")
    waiter = threading.Thread(target=captures, name="waiting-checkpoint")
    closer = threading.Thread(target=service.close, name="archive-close")
    active.start()
    try:
        assert capture.entered.wait(timeout=5)
        waiter.start()
        assert slot.contended.wait(timeout=5), "the waiting capture did not wait for the slot"
        closer.start()
        # Closing stops new work at once, then waits for the work it admitted.
        deadline = time.monotonic() + 5
        while service.status()["running"] and time.monotonic() < deadline:
            time.sleep(0.01)
        closer.join(timeout=0.05)
        assert closer.is_alive()
        assert uploader.close_calls == 0
        assert service.status()["running"] is False
    finally:
        capture.release.set()
        for thread in (active, waiter, closer):
            thread.join(timeout=5)

    assert not any(thread.is_alive() for thread in (active, waiter, closer))
    assert uploader.close_calls == 1
    assert len(capture.calls) == 1
    [failure] = failures
    assert isinstance(failure, SandboxError)
    assert "not running" in str(failure)
    assert service.status()["phases"] == {"checkpoint": {"pending": 0, "uploaded": 1, "failed": 1}}


def test_a_capture_that_waited_out_its_time_for_the_slot_copies_nothing() -> None:
    manager, capture = _Manager(_spec(), running=False), _Capture()
    readings = iter((0.0, 0.5))
    service = _service(
        manager,
        _Uploader(_config()),
        capture=capture,
        operation_timeout_s=1.0,
        clock=lambda: next(readings, 2.0),
    )
    service.start()

    with pytest.raises(SandboxError, match="timed out"):
        _capture(service, manager.current)

    assert capture.calls == []


def test_a_service_without_checkpoints_takes_none() -> None:
    manager = _Manager(_spec(), running=False)
    service = _service(manager, _Uploader(_config()), capture=None)
    service.start()

    assert service.status()["phases"] == {}
    with pytest.raises(SandboxError, match="not configured"):
        _capture(service, manager.current)
