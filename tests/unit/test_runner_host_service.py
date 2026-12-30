"""The host service: it claims up to its limit, and hands each turn to a child."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.claims import CLAIM_DEFAULTS
from tests.support.process_backend import ProcessBackend, recorded_preflight
from tests.support.process_state import (
    flush_profiling_sink,
    forget_profiling,
)
from tests.support.runner_fakes import (
    NoRuntimeDownloads as _NoRuntimeDownloads,
    SettingsSandboxManager as _SettingsSandboxManager,
)

from cloud_agent_host import claimed_job, runner
from cloud_agent_host.container import sandbox
from cloud_agent_host.service import (
    attempt_lease,
    host_capabilities,
    host_service,
    runner_stop,
    turn_launch,
)
from cloud_agent_host.service.enrollment import HostIdentity
from cloud_agent_host.service.host_runtime import (
    LAUNCH_NOT_STARTED,
    LAUNCH_STARTED,
    LAUNCH_UNCERTAIN,
    LaunchResult,
)
from cloud_agent_host.turn import shared_live_attempt, turn_child
from cloud_agent_shared import operation_profiling, shared_protocol
from cloud_agent_shared.profiling import schema
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

if TYPE_CHECKING:
    from collections.abc import Callable


class FakeHandle:
    def __init__(self) -> None:
        self.exit_code: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        # Service tests need a finite turn after the parent begins its drain,
        # just as real one-turn children eventually exit on their own. This is
        # deliberately not implemented through terminate(): graceful
        # deployment must not signal a child whose ownership is ambiguous.
        if self.exit_code is None and runner_stop.STOPPING.is_set():
            self.exit_code = 0
        return self.exit_code

    def terminate(self) -> None:
        self.terminated = True
        self.exit_code = 0

    def kill(self) -> None:
        self.killed = True
        self.exit_code = -9


class FakeHeartbeat:
    """What the loop reads off ``HostHeartbeat``: status, removal, credential."""

    last: FakeHeartbeat | None = None
    #: Whether ``start`` delivers a first heartbeat answer, as a reachable
    #: control plane does. Turned off to stand for one whose heartbeat fails.
    answers_on_start = True

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.identity: HostIdentity = kwargs["identity"]
        self.removed = __import__("threading").Event()
        self.started = False
        self.stopped = False
        self.wakes = 0
        FakeHeartbeat.last = self

    @property
    def status(self) -> str:
        return self.identity.status

    @property
    def claimable(self) -> bool:
        return self.identity.status == "online"

    @property
    def credential(self) -> str:
        return self.identity.credential

    def start(self) -> None:
        self.started = True
        # A real host beats at once, and that first answer carries the runtime
        # settings and archive policy; a fake that never answered holds every
        # claim back because the archive boundary has no environment fallback.
        if FakeHeartbeat.answers_on_start:
            if self.kwargs.get("on_settings") is not None:
                self.kwargs["on_settings"](dict(self.identity.settings))
            if self.kwargs.get("on_sandbox_archive_settings") is not None:
                settings = self.identity.sandbox_archive_settings
                self.kwargs["on_sandbox_archive_settings"](
                    None if settings is None else dict(settings)
                )
            # These callbacks model the first answer itself. A wake raised
            # while applying that same answer cannot make it arrive sooner;
            # keep later assertions scoped to post-start state changes.
            self.wakes = 0

    def stop(self) -> None:
        self.stopped = True

    def wake(self) -> None:
        self.wakes += 1


def _wait_times_out(**kwargs: Any) -> host_service.WorkWait:
    time.sleep(kwargs["timeout_s"])
    return host_service.WorkWait("token")


@pytest.fixture
def service(monkeypatch):
    """``run_forever`` with its enrollment, heartbeat and attestation stubbed."""
    runner_stop.STOPPING.clear()
    monkeypatch.setenv("AGENT_DEPLOYMENT_SHA", "sha")
    monkeypatch.setenv("AGENT_HOST_SLOTS", "3")
    identity = HostIdentity(
        host="host-a",
        credential="host-cred",
        status="online",
        sandbox_archive_settings=SandboxArchivePolicy().as_dict(),
    )
    monkeypatch.setattr(host_service, "ensure_enrolled", lambda **_kw: identity)
    monkeypatch.setattr(host_service, "HostHeartbeat", FakeHeartbeat)
    monkeypatch.setattr(host_service, "sandbox_manager_from_env", _SettingsSandboxManager)
    monkeypatch.setattr(shared_live_attempt, "sandbox_manager_from_env", _SettingsSandboxManager)
    monkeypatch.setattr(host_service, "_start_host_capacity_collector", lambda _b: None)
    # Its worker asks the real Docker daemon, from a thread of its own, and
    # that would race the patched ``time.sleep`` these tests script.
    monkeypatch.setattr(host_service, "RuntimeDownloads", _NoRuntimeDownloads)
    for module in (host_service, host_capabilities):
        monkeypatch.setattr(
            module,
            "_shared_live_host_capabilities",
            lambda _b, _s: [shared_protocol.SHARED_SANDBOX_CAPABILITY],
        )
    monkeypatch.setattr(host_service, "_shared_live_deployment_ready", lambda _b, _s: True)
    # The service is a loop that idles rather than exiting, which is what a
    # host does. A test drives it by scripting the queue and lets this stop it
    idle = {"n": 0}

    def sleep(_seconds: float) -> None:
        idle["n"] += 1
        if idle["n"] >= 20:
            runner_stop.STOPPING.set()

    monkeypatch.setattr(time, "sleep", sleep)
    # A wait at capacity ends early only when a slot comes free; these fakes free
    # none, so it is one more scripted sleep (see test_runner_host_slot_wait).
    monkeypatch.setattr(host_service.TurnPool, "wait_for_slot", lambda _p, s: time.sleep(s))
    # A wait that nothing ends early, so an idle host sleeps its interval as
    # these tests expect. The waiting itself is tested below.
    monkeypatch.setattr(host_service, "wait_for_work", _wait_times_out)
    backend = ProcessBackend(acknowledged_unsafe=True)
    monkeypatch.setattr(backend, "check_ready", lambda **_kw: None)

    released: list[tuple[str, str]] = []
    monkeypatch.setattr(
        host_service,
        "release_turn",
        lambda *, base_url, worker_token, job_id, reason, client: (
            released.append((job_id, reason)) or True
        ),
    )
    yield identity, backend, released
    runner_stop.STOPPING.clear()


def _serve(backend, *, launch: Callable[[dict], LaunchResult]) -> int:
    """Run the host service against a scripted queue and scripted launches."""
    return host_service.run_forever(
        base_url="http://control",
        worker_id="runner-a",
        backend=backend,
        host="host-a",
        spawn_turn=launch,
        tick_s=0.0,
    )


def _queue(jobs: list[dict], *, stop_after: int | None = None) -> Callable[..., dict | None]:
    """A claim endpoint that hands out ``jobs`` and then stops the service."""
    handed = {"n": 0}

    def claim(**_kwargs: Any) -> dict | None:
        if handed["n"] >= len(jobs):
            runner_stop.STOPPING.set()
            return None
        job = jobs[handed["n"]]
        handed["n"] += 1
        if stop_after is not None and handed["n"] >= stop_after:
            runner_stop.STOPPING.set()
        return job

    return claim


def _job(n: int) -> dict:
    return {"job_id": f"ajob_{n}", "attempt_id": n, "worker_token": f"ajt.{n}"}


def _delivered_job() -> dict[str, Any]:
    return {
        **CLAIM_DEFAULTS,
        **_job(1),
        "thread_id": "athr_1",
        "attempt_no": 1,
        "repo": "o/n",
        "task_prompt": "do it",
        "runtime": "claude-code",
        "model": "m",
    }


def _startup_job() -> dict[str, Any]:
    return {**_delivered_job(), "attempt_id": 7, "worker_token": "ajt.a.b"}


def test_the_deployment_canary_always_runs_the_full_probe(monkeypatch):
    import io
    import os

    from cloud_agent_host.container.sandbox import ContainerBackend

    read_fd, write_fd = os.pipe()
    backend = ContainerBackend(image="sandbox", runtime="io.containerd.kata.v2")
    events = []
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr(turn_child, "build_backend_from_env", lambda: backend)
    monkeypatch.setattr(turn_child, "preflight", recorded_preflight(backend, events))
    monkeypatch.setattr(backend, "check_network", lambda: pytest.fail("canary skipped the probe"))
    try:
        assert (
            turn_child._serve_turn(
                handover_fd=write_fd,
                base_url="http://control",
                worker_id="runner-a",
                host="host-a",
            )
            == 0
        )
        assert events == ["full"]
        assert os.read(read_fd, 256).decode().startswith("declined")
    finally:
        os.close(read_fd)


def test_a_handover_read_error_keeps_the_spawned_child_tracked(monkeypatch):
    """Once spawned, an ambiguous child must remain in the graceful-drain set."""
    import errno
    import io
    from types import SimpleNamespace

    from cloud_agent_host.service import host_runtime as host_runtime_mod, host_service

    process = SimpleNamespace(stdin=io.BytesIO(), killed=False)

    def kill() -> None:
        process.killed = True

    process.kill = kill
    monkeypatch.setattr(subprocess, "Popen", lambda *_args, **_kwargs: process)

    def broken_select(*_args, **_kwargs):
        raise OSError(errno.EIO, "handover pipe failed")

    monkeypatch.setattr(host_runtime_mod.select, "select", broken_select)

    result = host_service.spawn_turn(
        _delivered_job(),
        base_url="http://control",
        worker_id="runner-a",
        host="host-a",
    )

    assert result.outcome == LAUNCH_UNCERTAIN
    assert result.handle is process
    assert "handover failed (OSError)" in result.detail
    assert not process.killed


def test_a_handover_pipe_failure_is_not_started(monkeypatch):
    """Failure before a process exists may safely hand the claim back."""
    import errno

    def broken_pipe():
        raise OSError(errno.EMFILE, "too many open files")

    monkeypatch.setattr(os, "pipe", broken_pipe)
    result = host_service.spawn_turn(
        _delivered_job(),
        base_url="http://control",
        worker_id="runner-a",
        host="host-a",
    )

    assert result.outcome == LAUNCH_NOT_STARTED
    assert result.handle is None
    assert "handover pipe" in result.detail


def test_handover_eof_keeps_the_spawned_child_tracked(monkeypatch):
    """A failed accepted write and a pre-answer exit both look like EOF."""
    import io
    import os
    from types import SimpleNamespace

    process = SimpleNamespace(stdin=io.BytesIO(), killed=False, waited=False)

    def kill() -> None:
        process.killed = True

    def wait(*, timeout: float) -> int:
        process.waited = True
        return 0

    process.kill = kill
    process.wait = wait
    monkeypatch.setattr(subprocess, "Popen", lambda *_args, **_kwargs: process)

    def eof(fd: int) -> str:
        os.close(fd)
        return ""

    monkeypatch.setattr(turn_launch, "read_handover", eof)

    result = host_service.spawn_turn(
        _delivered_job(),
        base_url="http://control",
        worker_id="runner-a",
        host="host-a",
    )

    assert result.outcome == LAUNCH_UNCERTAIN
    assert result.handle is process
    assert not process.killed
    assert not process.waited


def test_ctrl_c_during_handover_kills_and_reaps_the_untracked_child(monkeypatch):
    """Immediate shutdown owns a child that TurnPool has not received yet."""
    import io
    import os
    from types import SimpleNamespace

    process = SimpleNamespace(stdin=io.BytesIO(), killed=False, waited=False)

    def kill() -> None:
        process.killed = True

    def wait(*, timeout: float) -> int:
        assert timeout == 10
        process.waited = True
        return -9

    process.kill = kill
    process.wait = wait
    monkeypatch.setattr(subprocess, "Popen", lambda *_args, **_kwargs: process)

    def interrupted_read(fd: int) -> str:
        os.close(fd)
        raise KeyboardInterrupt

    monkeypatch.setattr(turn_launch, "read_handover", interrupted_read)

    with pytest.raises(KeyboardInterrupt):
        host_service.spawn_turn(
            _delivered_job(),
            base_url="http://control",
            worker_id="runner-a",
            host="host-a",
        )

    assert process.killed
    assert process.waited


class FakeQualification:
    """What ``run_forever`` uses of ``HostQualification``: one scripted answer per refresh."""

    def __init__(self, backend: Any, answers: list[Any], events: list[str]) -> None:
        self.backend = backend
        self.answers = list(answers)
        self.events = events
        self.calls = 0

    def refresh(self) -> bool:
        self.calls += 1
        self.events.append("refresh")
        answer = self.answers.pop(0) if self.answers else True
        if isinstance(answer, Exception):
            raise answer
        return bool(answer)

    def verdict(self) -> None:
        return None

    def handover(self) -> dict[str, Any]:
        return {}


def _qualifications(answers: list[Any], events: list[str]) -> Any:
    """Stands in for ``HostQualification``: a scripted fake, however ``run_forever`` asks."""
    return lambda backend, **_asked: FakeQualification(backend, answers, events)


def _qualified_backend(monkeypatch, events: list[str]):
    from cloud_agent_host.container.sandbox import ContainerBackend

    backend = ContainerBackend(image="sandbox")
    monkeypatch.setattr(host_service, "preflight", recorded_preflight(backend, events))
    monkeypatch.setattr(backend, "check_network", lambda: events.append("network"))
    monkeypatch.setattr(backend, "version_stamp", lambda **_: {})
    return backend


@pytest.mark.parametrize("qualified", [True, False])
def test_the_host_proves_its_runtime_once_at_start(service, monkeypatch, qualified):
    """The probe at start becomes the verdict its children inherit."""
    events: list[str] = []
    backend = _qualified_backend(monkeypatch, events)
    monkeypatch.setattr(host_service, "HostQualification", _qualifications([qualified], events))
    monkeypatch.setattr(host_service, "claim_payload", lambda **_k: runner_stop.STOPPING.set())
    held = frozenset({("claude-code", "2.1.300")})
    monkeypatch.setattr(_NoRuntimeDownloads, "targets", lambda _self: held)
    assert (
        host_service.run_forever(
            base_url="http://control", worker_id="runner-a", backend=backend, host="host-a"
        )
        == 0
    )
    assert events[:2] == (["refresh", "network"] if qualified else ["refresh", "full"])
    # A menu too long to report leaves the least needed versions off its
    # version stamp; the ones this host was told to hold are needed.
    assert backend.downloaded_versions.targets is not None
    assert backend.downloaded_versions.targets() == held


def test_runtime_qualification_failure_pauses_claims_until_recovered(service, monkeypatch):
    from cloud_agent_host.container.sandbox import SandboxError

    events: list[str] = []
    backend = _qualified_backend(monkeypatch, events)
    qualification = FakeQualification(
        backend, [True, SandboxError("runtime updating"), True], events
    )
    monkeypatch.setattr(host_service, "HostQualification", lambda _backend, **_k: qualification)

    def sleep(seconds):
        assert seconds == 5
        assert "runtime updating" in FakeHeartbeat.last.kwargs["report"]()["launch_error"]
        events.append("backoff")

    def claim(**_kwargs):
        events.append("claim")
        assert FakeHeartbeat.last.kwargs["report"]()["launch_error"] == ""
        runner_stop.STOPPING.set()
        return _job(1)

    def spawn(payload, **kwargs):
        assert kwargs["qualification"] is qualification
        events.append("launch")
        handle = FakeHandle()
        handle.exit_code = 0
        return LaunchResult(LAUNCH_STARTED, handle)

    monkeypatch.setattr(time, "sleep", sleep)
    monkeypatch.setattr(host_service, "claim_payload", claim)
    monkeypatch.setattr(host_service, "spawn_turn", spawn)
    assert (
        host_service.run_forever(
            base_url="http://control", worker_id="runner-a", backend=backend, host="host-a"
        )
        == 0
    )
    assert events == ["refresh", "network", "refresh", "backoff", "refresh", "claim", "launch"]


def test_a_persisting_qualification_failure_is_reported_once(service, monkeypatch):
    """The retry backs off inside the qualification; the loop must not add noise."""
    from cloud_agent_host.container.sandbox import SandboxError

    events: list[str] = []
    backend = _qualified_backend(monkeypatch, events)
    failure = SandboxError("observer self-test failed")
    answers = [True, failure, failure, failure, True]
    monkeypatch.setattr(host_service, "HostQualification", _qualifications(answers, events))
    warnings: list[str] = []
    monkeypatch.setattr(
        attempt_lease.logger, "warning", lambda event, *a, **k: warnings.append(event)
    )
    monkeypatch.setattr(host_service, "claim_payload", lambda **_k: runner_stop.STOPPING.set())
    assert (
        host_service.run_forever(
            base_url="http://control", worker_id="runner-a", backend=backend, host="host-a"
        )
        == 0
    )
    assert warnings.count("agent_runtime_qualification_failed") == 1
    assert FakeHeartbeat.last.wakes == 2, "one beat reports the failure and one clears it"


@pytest.mark.parametrize("reusable", [False, True])
def test_repaired_image_is_refreshed_but_claims_always_require_current_attestation(
    service, monkeypatch, reusable
):
    events: list[str] = []
    backend = _qualified_backend(monkeypatch, events)
    fake = FakeQualification(backend, [reusable] * 3, events)
    monkeypatch.setattr(host_service, "HostQualification", lambda _backend, **_k: fake)
    monkeypatch.setattr(backend, "version_stamp", lambda **_: {"compatible": fake.calls >= 3})

    def ready(_backend, stamp):
        events.append("gate")
        return stamp["compatible"]

    def sleep(_seconds):
        events.append("wait")
        assert events.count("wait") <= 1, "stale attestation must not prevent checking a repair"
        assert "claim" not in events, "an incompatible image must never claim"

    def claim(**_kwargs):
        assert fake.calls == 3
        events.append("claim")
        runner_stop.STOPPING.set()
        return _job(1)

    def spawn(_payload, **_kwargs):
        handle = FakeHandle()
        handle.exit_code = 0
        return LaunchResult(LAUNCH_STARTED, handle)

    monkeypatch.setattr(host_service, "_shared_live_deployment_ready", ready)
    monkeypatch.setattr(time, "sleep", sleep)
    monkeypatch.setattr(host_service, "claim_payload", claim)
    monkeypatch.setattr(host_service, "spawn_turn", spawn)
    assert (
        host_service.run_forever(
            base_url="http://control", worker_id="runner-a", backend=backend, host="host-a"
        )
        == 0
    )
    # The first two entries are the check at start, by probe or by preflight.
    assert events[2:] == ["refresh", "gate", "wait", "refresh", "gate", "claim"]


# ── The limit ──────────────────────────────────────────────────────────


def test_the_service_claims_up_to_its_default_limit_and_no_further(service, monkeypatch):
    identity, backend, released = service
    monkeypatch.setattr(host_service, "claim_payload", _queue([_job(n) for n in range(10)]))
    live: list[FakeHandle] = []
    peak = {"n": 0}

    def launch(_job_payload: dict) -> LaunchResult:
        handle = FakeHandle()
        live.append(handle)
        peak["n"] = max(peak["n"], sum(1 for h in live if h.exit_code is None))
        return LaunchResult(LAUNCH_STARTED, handle)

    assert _serve(backend, launch=launch) == 0

    # Three claimed, and then nothing: the fourth would have exceeded the limit
    # and the loop stops asking rather than claiming and queuing locally.
    assert len(live) == 3
    assert peak["n"] == 3
    assert identity.slots_desired is None
    assert released == [], "a turn that started is never handed back"


def test_enrollment_advertises_what_every_heartbeat_advertises(service, monkeypatch):
    """A newly enrolled host is not shown without a capability its first beat adds."""
    identity, backend, _released = service
    enrolled: dict[str, Any] = {}

    def ensure_enrolled(**kwargs: Any) -> HostIdentity:
        enrolled.update(kwargs)
        return identity

    monkeypatch.setattr(host_service, "ensure_enrolled", ensure_enrolled)
    monkeypatch.setattr(host_service, "claim_payload", _queue([]))

    _serve(backend, launch=lambda _payload: LaunchResult(LAUNCH_NOT_STARTED, None))

    beat = FakeHeartbeat.last
    assert beat is not None
    assert enrolled["capabilities"] == beat.kwargs["report"]()["capabilities"]
    assert shared_protocol.SHARED_SANDBOX_CAPABILITY in enrolled["capabilities"]


def test_each_turn_is_handed_the_admin_settings_from_the_latest_beat(service, monkeypatch):
    """A value saved between two claims reaches the second turn and never the first."""
    _identity, backend, _released = service
    monkeypatch.setattr(host_service, "claim_payload", _queue([_job(0), _job(1)]))
    handed: list[dict] = []

    def launch(payload: dict) -> LaunchResult:
        handed.append(payload)
        if len(handed) == 1:
            # The heartbeat thread adopting an answer, between the two claims.
            FakeHeartbeat.last.kwargs["on_settings"](
                {"agent_timeout_s": 900, "terminal_max_sessions": 16}
            )
        handle = FakeHandle()
        handle.exit_code = 0
        return LaunchResult(LAUNCH_STARTED, handle)

    _serve(backend, launch=launch)

    assert handed[0]["_host_settings"]["agent_timeout_s"] == 7200
    assert handed[1]["_host_settings"]["agent_timeout_s"] == 900
    assert "terminal_max_sessions" not in handed[1]["_host_settings"], (
        "the sandbox manager's, not a turn's"
    )
    beat = FakeHeartbeat.last
    report = beat.kwargs["report"]()
    applied, local = report["settings_applied"], report["settings_local"]
    assert (applied["agent_timeout_s"], local["agent_timeout_s"]) == (900, 7200)
    assert beat.wakes >= 1, "a changed report is sent now, not an interval later"


def test_a_host_without_an_archive_policy_answer_never_claims(service, monkeypatch):
    """Nor without the admin's settings, which come with the same answer."""
    _identity, backend, _released = service
    monkeypatch.setattr(FakeHeartbeat, "answers_on_start", False)
    claims: list[dict[str, Any]] = []

    def claim(**_kwargs: Any) -> dict[str, Any]:
        payload = _job(0)
        claims.append(payload)
        return payload

    monkeypatch.setattr(host_service, "claim_payload", claim)
    launched: list[dict] = []

    def launch(payload: dict) -> LaunchResult:
        launched.append(payload)
        handle = FakeHandle()
        handle.exit_code = 0
        return LaunchResult(LAUNCH_STARTED, handle)

    _serve(backend, launch=launch)

    assert claims == []
    assert launched == []


def test_a_lowered_limit_stops_claiming_without_touching_a_running_turn(service, monkeypatch):
    """The shrink-while-full case: nothing is interrupted, nothing more is taken."""
    identity, backend, _released = service
    identity.slots_desired = 4
    live: list[FakeHandle] = []

    def claim(**_kwargs: Any) -> dict | None:
        if len(live) >= 4:
            # Full at four; the operator now types two.
            identity.slots_desired = 2
            runner_stop.STOPPING.set()
            return None
        return _job(len(live))

    def launch(_payload: dict) -> LaunchResult:
        handle = FakeHandle()
        live.append(handle)
        return LaunchResult(LAUNCH_STARTED, handle)

    monkeypatch.setattr(host_service, "claim_payload", claim)
    _serve(backend, launch=launch)

    assert len(live) == 4, "the four already running are still four"
    assert all(handle.exit_code == 0 for handle in live), "they finished; none was killed"
    assert not any(handle.killed for handle in live)


def test_reversing_the_limit_repeatedly_converges_on_the_last_one(service, monkeypatch):
    """3 → 10 → 3 → 8, with the loop never claiming past whichever is current."""
    identity, backend, _released = service
    script = [10, 3, 8]
    live: list[FakeHandle] = []
    breaches: list[tuple[int, int]] = []

    def claim(**_kwargs: Any) -> dict | None:
        if script:
            identity.slots_desired = script.pop(0)
            return None
        if len(live) >= 8:
            runner_stop.STOPPING.set()
            return None
        return _job(len(live))

    def launch(_payload: dict) -> LaunchResult:
        handle = FakeHandle()
        live.append(handle)
        current = identity.slots_desired or 3
        if len(live) > current:
            breaches.append((len(live), current))
        return LaunchResult(LAUNCH_STARTED, handle)

    monkeypatch.setattr(host_service, "claim_payload", claim)
    _serve(backend, launch=launch)

    assert breaches == [], f"claimed past the limit in force: {breaches}"
    assert len(live) == 8, "and it settles on the last number, not an intermediate one"
    beat = FakeHeartbeat.last
    assert beat is not None and beat.kwargs["report"]()["slots_total"] == 8
    assert beat.wakes >= 1, "a limit this host adopted is told to the scheduler now"


def test_clearing_the_limit_returns_the_host_to_its_default_without_a_restart(service, monkeypatch):
    """*Host default* on the page has to reach the machine, not just the row."""
    identity, backend, _released = service
    identity.slots_desired = 8
    live: list[FakeHandle] = []
    cleared = {"done": False}

    def claim(**_kwargs: Any) -> dict | None:
        if len(live) >= 4 and not cleared["done"]:
            # Four running under the saved 8; the operator now clears it.
            identity.slots_desired = None
            cleared["done"] = True
            return None
        return _job(len(live))

    def launch(_payload: dict) -> LaunchResult:
        handle = FakeHandle()
        live.append(handle)
        return LaunchResult(LAUNCH_STARTED, handle)

    monkeypatch.setattr(host_service, "claim_payload", claim)
    _serve(backend, launch=launch)

    # Back on its own default of three, which it is already over, so it takes
    # nothing more and interrupts nothing.
    assert len(live) == 4
    beat = FakeHeartbeat.last
    assert beat is not None and beat.kwargs["report"]()["slots_total"] == 3


# ── Handing a turn over ────────────────────────────────────────────────


def test_a_turn_that_never_started_goes_back_to_the_queue(service, monkeypatch):
    _identity, backend, released = service
    monkeypatch.setattr(host_service, "claim_payload", _queue([_job(1)]))

    _serve(
        backend,
        launch=lambda _p: LaunchResult(LAUNCH_NOT_STARTED, None, "could not start"),
    )

    assert released == [("ajob_1", "launch_failed")]


def test_an_uncertain_handover_is_never_handed_back(service, monkeypatch):
    """Silence is not proof. The turn stays claimed and its lease decides."""
    _identity, backend, released = service
    monkeypatch.setattr(host_service, "claim_payload", _queue([_job(1)], stop_after=1))

    class NaturallyFinishingHandle(FakeHandle):
        def __init__(self) -> None:
            super().__init__()
            self.polls = 0

        def poll(self) -> int | None:
            self.polls += 1
            if self.polls >= 2:
                self.exit_code = 0
            return self.exit_code

    handle = NaturallyFinishingHandle()

    _serve(
        backend,
        launch=lambda _p: LaunchResult(LAUNCH_UNCERTAIN, handle, "no answer"),
    )

    assert released == []
    assert handle.polls >= 2, "still waited for, like any other turn in flight"
    assert not handle.terminated and not handle.killed


def test_a_turn_with_no_worker_token_is_not_released(service, monkeypatch):
    """Nothing to authenticate with is not a reason to guess at the job's state."""
    _identity, backend, released = service
    monkeypatch.setattr(
        host_service, "claim_payload", _queue([{"job_id": "ajob_1", "attempt_id": 1}])
    )

    _serve(
        backend,
        launch=lambda _p: LaunchResult(LAUNCH_NOT_STARTED, None, "could not start"),
    )

    assert released == []


# ── Staying alive ──────────────────────────────────────────────────────


def test_a_drained_host_claims_nothing_and_keeps_heartbeating(service, monkeypatch):
    identity, backend, _released = service
    identity.status = "draining"
    claimed = {"n": 0}

    def claim(**_kwargs: Any) -> dict | None:
        claimed["n"] += 1
        return _job(claimed["n"])

    monkeypatch.setattr(host_service, "claim_payload", claim)

    _serve(backend, launch=lambda _p: LaunchResult(LAUNCH_STARTED, FakeHandle()))

    assert claimed["n"] == 0, "draining means take no new work"
    beat = FakeHeartbeat.last
    assert beat is not None and beat.started and beat.stopped


def test_an_unreachable_control_plane_does_not_end_the_service(service, monkeypatch):
    """The queue comes back when the control plane does; the host keeps waiting."""
    _identity, backend, _released = service
    attempts = {"n": 0}

    def claim(**_kwargs: Any) -> dict | None:
        attempts["n"] += 1
        if attempts["n"] <= 3:
            raise claimed_job.ClaimUnreachable("connection refused")
        runner_stop.STOPPING.set()
        return None

    monkeypatch.setattr(host_service, "claim_payload", claim)

    assert _serve(backend, launch=lambda _p: LaunchResult(LAUNCH_STARTED, FakeHandle())) == 0
    assert attempts["n"] == 4, "it kept asking rather than exiting"
    beat = FakeHeartbeat.last
    assert beat is not None and beat.stopped


def test_a_rejected_credential_stops_claiming_and_stays_down_until_stopped(service, monkeypatch):
    """Exiting would let the restart policy start it, and a fresh self-test, again."""
    _identity, backend, _released = service
    claims = {"n": 0}

    def claim(**_kwargs: Any) -> dict | None:
        claims["n"] += 1
        beat = FakeHeartbeat.last
        assert beat is not None
        beat.removed.set()
        return None

    monkeypatch.setattr(host_service, "claim_payload", claim)
    # Until the service builds its own, the last heartbeat is an earlier
    # test's, which has stopped already.
    monkeypatch.setattr(FakeHeartbeat, "last", None)
    served: list[int] = []
    thread = threading.Thread(
        target=lambda: served.append(
            _serve(backend, launch=lambda _p: LaunchResult(LAUNCH_STARTED, FakeHandle()))
        ),
        daemon=True,
    )
    thread.start()
    # Not time.sleep: the fixture turns that into the service's stop signal.
    pause = threading.Event()
    for _ in range(500):
        if FakeHeartbeat.last is not None and FakeHeartbeat.last.stopped:
            break
        pause.wait(0.01)
    beat = FakeHeartbeat.last
    assert beat is not None and beat.stopped, "it stops heartbeating"
    thread.join(timeout=0.2)
    assert thread.is_alive(), "it stays up rather than exiting into a restart"
    assert claims["n"] == 1, "and claims nothing more"

    runner_stop.STOPPING.set()  # what `docker stop` sends
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert served == [0]


def test_a_bad_default_limit_is_a_startup_error_naming_the_variable(service, monkeypatch):
    _identity, backend, _released = service
    monkeypatch.setenv("AGENT_HOST_SLOTS", "1")

    with pytest.raises(RuntimeError, match="AGENT_HOST_SLOTS"):
        host_service.run_forever(
            base_url="http://control",
            worker_id="runner-a",
            backend=backend,
            host="host-a",
            spawn_turn=lambda _p: LaunchResult(LAUNCH_STARTED, FakeHandle()),
            tick_s=0.0,
        )


# ── Waiting for work ───────────────────────────────────────────────────


def test_an_idle_host_waits_for_work_instead_of_sleeping(service, monkeypatch):
    """Each wait hands back the token the last one returned, taken before the claim."""
    identity, backend, _released = service
    order: list[str] = []
    waits: list[dict[str, Any]] = []

    def claim(**_kwargs: Any) -> None:
        order.append("claim")
        if len(waits) == 2:
            runner_stop.STOPPING.set()

    def wait(**kwargs: Any) -> host_service.WorkWait:
        order.append("wait")
        waits.append(kwargs)
        identity.credential = f"rotated-{len(waits)}"
        return host_service.WorkWait(f"token-{len(waits)}")

    monkeypatch.setattr(host_service, "claim_payload", claim)
    monkeypatch.setattr(host_service, "wait_for_work", wait)
    monkeypatch.setattr(time, "sleep", lambda seconds: order.append(f"sleep {seconds}"))
    draws = [1.0, 0.5, 0.75]
    monkeypatch.setattr(host_service.random, "uniform", lambda *_bounds: draws.pop(0))

    assert (
        host_service.run_forever(
            base_url="http://control",
            worker_id="runner-a",
            backend=backend,
            host="host-a",
            spawn_turn=lambda _p: LaunchResult(LAUNCH_STARTED, FakeHandle()),
        )
        == 0
    )
    assert order == ["claim", "wait"] * 3, "the wait takes the place of the sleep"
    assert [(w["since"], w["host_credential"]) for w in waits] == [
        (None, "host-cred"),
        ("token-1", "rotated-1"),
        ("token-2", "rotated-2"),
    ]
    assert [w["timeout_s"] for w in waits] == [5.0, 2.5, 3.75], "a random half to all of the poll"
    assert {w["base_url"] for w in waits} == {"http://control"}


def test_claims_waits_and_releases_share_one_client_the_loop_closes(service, monkeypatch):
    """Each of these used to open a connection: with the environment claim, three a cycle."""
    _identity, backend, _released = service
    used: list[tuple[str, Any]] = []
    jobs = [_job(1)]

    def claim(**kwargs: Any) -> dict | None:
        used.append(("claim", kwargs["client"]))
        if jobs:
            return jobs.pop()
        runner_stop.STOPPING.set()
        return None

    def wait(**kwargs: Any) -> host_service.WorkWait:
        used.append(("wait", kwargs["client"]))
        return host_service.WorkWait("token")

    def release(**kwargs: Any) -> bool:
        used.append(("release", kwargs["client"]))
        return True

    monkeypatch.setattr(host_service, "claim_payload", claim)
    monkeypatch.setattr(host_service, "wait_for_work", wait)
    monkeypatch.setattr(host_service, "release_turn", release)

    assert (
        host_service.run_forever(
            base_url="http://control",
            worker_id="runner-a",
            backend=backend,
            host="host-a",
            spawn_turn=lambda _p: LaunchResult(LAUNCH_NOT_STARTED, None, "could not start"),
        )
        == 0
    )
    assert [call for call, _client in used] == ["claim", "release", "claim", "wait"]
    [client] = {id(client): client for _call, client in used}.values()
    assert isinstance(client, httpx.Client)
    assert client.is_closed, "the host's client outlived the loop that owned it"


def test_an_empty_claims_proof_is_the_one_its_environment_poll_presents(service, monkeypatch):
    """Built once a pass: the environment-test claim used to build a second one."""
    _identity, _process_backend, _released = service
    backend = sandbox.ContainerBackend(image="img")
    monkeypatch.setattr(host_service, "preflight", lambda _backend: None)
    monkeypatch.setattr(
        backend, "version_stamp", lambda **_: {"sandbox_image_digest": "sha256:" + "a" * 64}
    )
    attest = host_capabilities.claim_attestation
    built: list[dict[str, Any]] = []
    sent: list[dict[str, Any]] = []
    polled: list[tuple[str, Any]] = []

    def counted(*args: Any, **kwargs: Any) -> dict[str, Any]:
        built.append(attest(*args, **kwargs))
        return built[-1]

    def claim(**kwargs: Any) -> None:
        sent.append(kwargs["attestation"])
        if len(sent) == 2:
            runner_stop.STOPPING.set()

    class _Worker:
        busy = False

        def __init__(self, _base_url: str, _backend: Any, **_kwargs: Any) -> None:
            pass

        def poll(self, credential: str, attestation: Any, _answer: Any, **_kwargs: Any) -> None:
            polled.append((credential, attestation))

        def close(self) -> None:
            pass

    monkeypatch.setattr(host_service, "claim_attestation", counted)
    monkeypatch.setattr(host_service, "claim_payload", claim)
    monkeypatch.setattr("cloud_agent_host.service.host_service.EnvironmentTestWorker", _Worker)

    assert _serve(backend, launch=lambda _p: LaunchResult(LAUNCH_STARTED, FakeHandle())) == 0
    assert len(built) == len(sent) == 2, "one proof a pass"
    assert [credential for credential, _proof in polled] == ["host-cred", "host-cred"]
    assert all(proof is claimed for (_credential, proof), claimed in zip(polled, sent, strict=True))


# ── The child ──────────────────────────────────────────────────────────


def test_a_turn_process_declines_when_its_backend_is_not_usable(monkeypatch):
    """Preflight is a read-only probe, so it belongs before the acceptance."""
    import io
    import os

    from cloud_agent_host.container.sandbox import SandboxError
    from cloud_agent_host.service.host_runtime import encode_turn

    read_fd, write_fd = os.pipe()
    payload = _startup_job()
    monkeypatch.setattr("sys.stdin", io.StringIO(encode_turn(payload).decode()))
    ran: list[str] = []
    monkeypatch.setattr(turn_child, "run_turn", lambda *a, **k: ran.append("ran") or 0)

    def build() -> Any:
        backend = ProcessBackend(acknowledged_unsafe=True)
        monkeypatch.setattr(
            backend, "check_ready", lambda **_kw: (_ for _ in ()).throw(SandboxError("no docker"))
        )
        return backend

    monkeypatch.setattr(turn_child, "build_backend_from_env", build)

    # Non-zero, because the deployment check reads this exit code: an image
    # that cannot preflight must fail the deploy, not pass it quietly.
    assert (
        turn_child._serve_turn(
            handover_fd=write_fd,
            base_url="http://control",
            worker_id="runner-a",
            host="host-a",
        )
        == 2
    )
    answer = os.read(read_fd, 256).decode()
    assert answer.startswith("declined"), answer
    assert "no docker" in answer
    assert ran == [], "nothing ran, so the host may put the turn straight back"
    os.close(read_fd)


def test_the_cli_routes_turn_mode_and_hides_its_flags(monkeypatch):
    parser = runner.build_parser()
    assert parser.parse_args([]).turn is False
    assert parser.parse_args(["--turn", "--handover-fd", "3"]).handover_fd == 3
    assert "--turn" not in parser.format_help()
    assert "--handover-fd" not in parser.format_help()

    calls: dict[str, Any] = {}
    monkeypatch.setenv("AGENT_CONTROL_PLANE_URL", "http://control")
    monkeypatch.setattr(runner, "configure_process_logging", lambda: None)
    monkeypatch.setattr(runner, "_serve_turn", lambda **kw: calls.setdefault("turn", kw) and 0)
    monkeypatch.setattr(runner, "run_forever", lambda **kw: calls.setdefault("service", kw) and 0)
    runner.main(["--turn", "--handover-fd", "9", "--host", "host-a"])
    runner.main(["--host", "host-a"])

    assert calls["turn"]["handover_fd"] == 9
    assert "handover_fd" not in calls["service"]


def test_turn_mode_without_a_handover_descriptor_is_refused(monkeypatch):
    """The host service supplies both flags; one alone is a hand-built command."""
    monkeypatch.setenv("AGENT_CONTROL_PLANE_URL", "http://control")
    monkeypatch.setattr(runner, "configure_process_logging", lambda: None)
    with pytest.raises(SystemExit):
        runner.main(["--turn", "--host", "host-a"])


def test_a_turn_is_accepted_only_after_its_preflight(monkeypatch):
    """The host must not count a turn as running before its backend has proved usable."""
    import io
    import os

    from cloud_agent_host.service.host_runtime import encode_turn

    read_fd, write_fd = os.pipe()
    os.set_blocking(read_fd, False)
    monkeypatch.setattr("sys.stdin", io.StringIO(encode_turn(_startup_job()).decode()))
    backend = ProcessBackend(acknowledged_unsafe=True)
    monkeypatch.setattr(turn_child, "build_backend_from_env", lambda: backend)
    answers: list[str] = []

    def preflight(**_kwargs: Any) -> None:
        with pytest.raises(BlockingIOError):
            os.read(read_fd, 256)

    def run(job: Any, **_kwargs: Any) -> int:
        # By the time the turn runs, the answer is already on the pipe.
        answers.append(os.read(read_fd, 256).decode().strip())
        assert job.job_id == "ajob_1"
        return 0

    monkeypatch.setattr(backend, "check_ready", preflight)
    monkeypatch.setattr(turn_child, "run_turn", run)

    code = turn_child._serve_turn(
        handover_fd=write_fd,
        base_url="http://control",
        worker_id="runner-a",
        host="host-a",
    )

    assert (code, answers) == (0, ["accepted ajob_1"])
    os.close(read_fd)


# ── A run that names the startup ───────────────────────────────────────


@pytest.fixture
def measured():
    """A process that has read no profiling policy, before the test and after it."""
    forget_profiling()
    yield
    forget_profiling()


@pytest.mark.parametrize("operations", [["attempt.startup"], ["attempt.startup", "files.open"]])
@pytest.mark.parametrize("source", ["configuration", "control plane"])
def test_a_run_that_names_the_startup_leaves_a_turn_as_it_is(
    service, measured, monkeypatch, caplog, tmp_path, source, operations
):
    """A deployment's configuration and a control plane one release behind may still name it."""
    _identity, backend, _released = service
    sink = tmp_path / "records.jsonl"
    descriptor = json.dumps(
        {
            "run_id": "run-1",
            "operations": operations,
            "expires_at": (datetime.now(UTC) + timedelta(minutes=30)).isoformat(),
            "max_operations": 10,
        }
    )
    monkeypatch.setenv(schema.ENV_PROFILING_SINK, str(sink))
    if source == "configuration":
        monkeypatch.setenv(
            operation_profiling.ENV_PROFILING_MODE, operation_profiling.MODE_ENVIRONMENT
        )
        monkeypatch.setenv(schema.ENV_PROFILING_RUN, descriptor)
    else:
        monkeypatch.setenv(operation_profiling.ENV_PROFILING_MODE, operation_profiling.MODE_ADMIN)
        operation_profiling.policy_store().publish(
            operation_profiling.ControlState(
                mode=operation_profiling.MODE_ADMIN,
                config_version=4,
                run=operation_profiling.parse_run(
                    descriptor, source=operation_profiling.SOURCE_ADMIN
                ),
            )
        )
    assert operation_profiling.active_run() is not None, "the run itself is in force"
    caplog.set_level("INFO", logger=operation_profiling.__name__)
    monkeypatch.setattr(host_service, "claim_payload", _queue([_delivered_job()]))
    handed: list[dict[str, Any]] = []

    def launch(payload: dict[str, Any]) -> LaunchResult:
        handed.append(payload)
        return LaunchResult(LAUNCH_STARTED, FakeHandle())

    assert _serve(backend, launch=launch) == 0

    [turn] = handed
    # The stages of the startup still travel with the turn, and nothing else does.
    assert turn[turn_launch.CLAIM_KEY]
    added = {key for key in turn if key.startswith("_")}
    assert added == {"_worker_id", *turn_launch.CHILD_HANDOFF_KEYS}
    flush_profiling_sink()
    assert not sink.exists()
    assert "agent_operation_profile" not in caplog.text
