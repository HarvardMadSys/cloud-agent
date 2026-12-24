"""Disk admission uses fresh attested capacity and preserves retained resumes."""

from __future__ import annotations

import io
import os
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest
from tests.support.claims import CLAIM_DEFAULTS
from tests.support.owners import connection_access
from tests.unit.test_runner_host_service import FakeHeartbeat, service as service

from cloud_agent_host import storage_admission
from cloud_agent_host.claimed_job import ClaimedJob
from cloud_agent_host.container.sandbox import ProcessBackend
from cloud_agent_host.host_capacity import StorageMissing, StorageSample
from cloud_agent_host.service import host_service, local_settings, runner_stop
from cloud_agent_host.service.host_runtime import HANDOVER_DECLINED, encode_turn
from cloud_agent_host.turn import turn_child


@pytest.mark.parametrize("available_mib,declined", [(1023, True), (1024, False), (2048, False)])
def test_new_allocation_reserve_uses_unprivileged_available_bytes(
    monkeypatch, available_mib, declined
):
    sample = StorageSample(
        total_bytes=10 * 1024**3,
        free_bytes=4 * 1024**3,
        available_bytes=available_mib * 1024**2,
        target="/var/lib/docker",
    )
    monkeypatch.setattr(
        storage_admission, "build_storage_probe", lambda: SimpleNamespace(sample=lambda: sample)
    )
    reason = storage_admission.new_sandbox_storage_error(minimum_mib=1024)
    assert bool(reason) is declined
    if reason:
        assert "Free storage" in reason
        assert "existing sessions can still resume" in reason


@pytest.mark.parametrize("sample", [None, StorageMissing(reason="unverified")])
def test_unknown_capacity_does_not_invent_a_storage_pressure_verdict(monkeypatch, sample):
    probe = None if sample is None else SimpleNamespace(sample=lambda: sample)
    monkeypatch.setattr(storage_admission, "build_storage_probe", lambda: probe)
    assert storage_admission.new_sandbox_storage_error(minimum_mib=1024) is None


def test_existing_sandbox_resume_does_not_depend_on_available_disk_space(monkeypatch):
    job = ClaimedJob(
        model_connection=connection_access("claude-code"),
        job_id="ajob_test",
        thread_id="athr_test",
        attempt_id=1,
        attempt_no=1,
        repo="owner/repo",
        base_sha=None,
        task_prompt="resume",
        runtime="codex",
        model="model",
        worker_token="worker",
        thread_sandbox={"sandbox_id": "asbx_existing"},
    )
    called = []
    monkeypatch.setattr(
        local_settings, "new_sandbox_storage_error", lambda **kw: called.append(kw) or "disk full"
    )
    assert (
        local_settings._new_sandbox_storage_error(job, {"storage_min_available_mib": 2048}) is None
    )
    assert called == []
    assert (
        local_settings._new_sandbox_storage_error(
            replace(job, thread_sandbox=None), {"storage_min_available_mib": 2048}
        )
        == "disk full"
    )
    assert called == [{"minimum_mib": 2048}]


def test_low_storage_declines_handover_before_the_turn_starts(monkeypatch):
    payload = {
        **CLAIM_DEFAULTS,
        "job_id": "ajob_test",
        "thread_id": "athr_test",
        "attempt_id": 1,
        "attempt_no": 1,
        "repo": "owner/repo",
        "task_prompt": "work",
        "runtime": "codex",
        "model": "model",
        "worker_token": "worker",
        "_host_settings": {"storage_min_available_mib": 2048},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(encode_turn(payload).decode()))
    monkeypatch.setattr(
        turn_child, "build_backend_from_env", lambda: ProcessBackend(acknowledged_unsafe=True)
    )
    monkeypatch.setattr(
        local_settings, "new_sandbox_storage_error", lambda **_kw: "storage reserve reached"
    )
    started = []
    monkeypatch.setattr(turn_child, "run_turn", lambda *_a, **_kw: started.append(True))
    read_fd, write_fd = os.pipe()
    try:
        assert (
            turn_child._serve_turn(
                handover_fd=write_fd,
                base_url="http://control",
                worker_id="runner",
                lease_ttl=120,
                agent_timeout_s=3600,
                host="host",
            )
            == 2
        )
        assert (
            os.read(read_fd, 4096)
            .decode()
            .startswith(f"{HANDOVER_DECLINED} storage reserve reached")
        )
        assert started == []
    finally:
        os.close(read_fd)


def test_a_host_with_low_storage_goes_on_claiming_and_says_what_it_leaves_out(service, monkeypatch):
    """Its own chats need no new sandbox, so their turns must still be asked for."""
    low = "new sandbox allocation declined: 900 MiB available"
    now: list[str | None] = [None]

    def measure(*, minimum_mib: float) -> str | None:
        assert minimum_mib == 1024
        return now[0]

    monkeypatch.setattr(local_settings, "new_sandbox_storage_error", measure)
    coming = iter([low, low, None])
    seen: list[tuple[bool, str, str, int]] = []

    def claim(**kwargs):
        beat = FakeHeartbeat.last
        assert beat is not None
        report = beat.kwargs["report"]()
        asked = bool(kwargs["attestation"]["storage_low"])
        seen.append((asked, report["new_sandbox_error"], report["launch_error"], beat.wakes))
        if len(seen) == 4:
            runner_stop.STOPPING.set()
        else:
            now[0] = next(coming)

    monkeypatch.setattr(host_service, "claim_payload", claim)
    assert (
        host_service.run_forever(
            base_url="http://control",
            worker_id="runner-a",
            backend=ProcessBackend(acknowledged_unsafe=True),
            host="host-a",
        )
        == 0
    )
    # It reports no launch error, and a change is sent at once.
    assert seen == [(False, "", "", 0), (True, low, "", 1), (True, low, "", 1), (False, "", "", 2)]


def _serve(monkeypatch, claim) -> None:
    monkeypatch.setattr(host_service, "claim_payload", claim)
    assert (
        host_service.run_forever(
            base_url="http://control",
            worker_id="runner-a",
            backend=ProcessBackend(acknowledged_unsafe=True),
            host="host-a",
            tick_s=0.01,
        )
        == 0
    )


def _reported() -> str:
    assert FakeHeartbeat.last is not None
    return FakeHeartbeat.last.kwargs["report"]()["new_sandbox_error"]


def test_a_beat_repeats_the_last_reading_and_measures_nothing(service, monkeypatch):
    """A file system that hangs must not hold up the beats."""
    readings: list[str] = []

    def measure(**_kw) -> str:
        readings.append("low")
        return "low"

    monkeypatch.setattr(local_settings, "new_sandbox_storage_error", measure)

    reported: list[str] = []

    def claim(**_kw) -> None:
        runner_stop.STOPPING.set()
        reported.extend([_reported(), _reported()])

    _serve(monkeypatch, claim)
    assert reported == ["low", "low"]
    # One before the first beat, which would clear what the control plane last read, and one
    # before the claim.
    assert len(readings) == 2


def test_the_shortage_ends_on_a_host_that_claims_nothing(service, monkeypatch):
    passes: list[str] = []

    def measure(**_kw) -> str | None:
        heartbeat = FakeHeartbeat.last
        if heartbeat is not None:
            heartbeat.identity.status = "draining"
            passes.append(_reported())
            if len(passes) == 4:
                runner_stop.STOPPING.set()
        return "low" if len(passes) < 3 else None

    monkeypatch.setattr(local_settings, "new_sandbox_storage_error", measure)
    _serve(monkeypatch, lambda **_kw: pytest.fail("a draining host claimed"))
    assert _reported() == ""
    assert passes[-1] == ""


def test_a_reading_that_does_not_end_is_reported_as_why_the_host_claims_nothing(
    service, monkeypatch
):
    clock = [1000.0]
    reported: list[str] = []
    monkeypatch.setattr(
        host_service, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda _s: None)
    )

    readings: list[None] = []

    def measure(**_kw) -> None:
        heartbeat = FakeHeartbeat.last
        assert heartbeat is not None
        readings.append(None)
        if len(readings) == 1:
            return
        for waited in (0.0, 59.0, 61.0):
            clock[0] = 1000.0 + waited
            reported.append(heartbeat.kwargs["report"]()["launch_error"])
        runner_stop.STOPPING.set()

    monkeypatch.setattr(local_settings, "new_sandbox_storage_error", measure)
    _serve(monkeypatch, lambda **_kw: None)
    assert reported[:2] == ["", ""]
    assert "does not answer" in reported[2]
    assert FakeHeartbeat.last is not None
    assert FakeHeartbeat.last.kwargs["report"]()["launch_error"] == ""


def test_a_first_reading_that_hangs_does_not_keep_the_host_from_reporting(service, monkeypatch):
    answers = threading.Event()
    first_beat: list[dict] = []
    started = FakeHeartbeat.start

    def start(self) -> None:
        first_beat.append(self.kwargs["report"]())
        answers.set()
        started(self)

    def measure(**_kw) -> str:
        assert answers.wait(30)
        return "low"

    def claim(**_kw) -> None:
        runner_stop.STOPPING.set()

    monkeypatch.setattr(FakeHeartbeat, "start", start)
    monkeypatch.setattr(host_service, "FIRST_STORAGE_ANSWER_S", 0.05)
    monkeypatch.setattr(local_settings, "new_sandbox_storage_error", measure)
    _serve(monkeypatch, claim)

    # The hang takes the place of the reason the control plane last read.
    assert "does not answer" in first_beat[0]["launch_error"]
    assert first_beat[0]["new_sandbox_error"] == ""
    assert _reported() == "low"


def test_the_first_beat_carries_the_first_reading(service, monkeypatch):
    first_beat: list[dict] = []
    started = FakeHeartbeat.start

    def start(self) -> None:
        first_beat.append(self.kwargs["report"]())
        started(self)

    monkeypatch.setattr(FakeHeartbeat, "start", start)

    def measure(**_kw) -> str:
        threading.Event().wait(0.2)
        return "low"

    monkeypatch.setattr(local_settings, "new_sandbox_storage_error", measure)
    _serve(monkeypatch, lambda **_kw: runner_stop.STOPPING.set())

    assert (first_beat[0]["launch_error"], first_beat[0]["new_sandbox_error"]) == ("", "low")
