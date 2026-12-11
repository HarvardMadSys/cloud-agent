"""When an idle host asks the control plane for an environment run.

Every idle environment-capable host asked every five seconds, and nearly every
ask found an empty queue. Now each wait's answer names the newest run the
control plane announced that no claim has taken, and a host asks when that is
one announced after its own last claim that found nothing, and otherwise once a
minute, so no run depends on an announcement arriving. Before its first wait,
after one failed, and after a claim that took a run or failed, it asks every
five seconds as before. The control plane's side is
``test_environment_run_wakes.py``.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.test_runner_host_service import service as service

from cloud_agent_host import environment_tests
from cloud_agent_host.container import sandbox
from cloud_agent_host.environment_tests import (
    BACKSTOP_INTERVAL_S,
    POLL_INTERVAL_S,
    EnvironmentClaimClock,
)
from cloud_agent_host.service import host_service, runner_stop
from cloud_agent_host.service.host_control import WorkWait
from cloud_agent_host.service.host_runtime import LAUNCH_STARTED, LaunchResult

#: An answer naming the run announced seventh by control-plane process ``cp``.
SEVENTH = WorkWait("cp:4:0", "cp:7")
#: The next answer, after an eighth was announced.
EIGHTH = WorkWait("cp:4:0", "cp:8")


def _found_nothing(
    answer: WorkWait | None = SEVENTH, *, at: float = 100.0
) -> EnvironmentClaimClock:
    """A clock whose claim at ``at``, sent under ``answer``, found nothing."""
    clock = EnvironmentClaimClock()
    assert clock.due(answer, now=at)
    clock.sending(answer, now=at)
    clock.answered(found=False)
    return clock


def test_after_a_claim_that_found_nothing_only_a_later_announcement_calls_for_one():
    clock = _found_nothing()
    assert not clock.due(SEVENTH, now=100.0 + POLL_INTERVAL_S)
    assert not clock.due(SEVENTH, now=100.0 + BACKSTOP_INTERVAL_S - 0.1)
    assert clock.due(EIGHTH, now=100.1), "a run announced since then: at once"


def test_with_nothing_announced_a_host_still_claims_once_a_minute():
    """A run whose announcement never arrived is found all the same."""
    clock = _found_nothing()
    assert clock.due(SEVENTH, now=100.0 + BACKSTOP_INTERVAL_S)
    assert clock.due(WorkWait("cp:4:0"), now=100.0 + BACKSTOP_INTERVAL_S)


def test_an_announcement_from_another_control_plane_process_calls_for_a_claim():
    """It restarted, or its listener reconnected: what was queued meanwhile is unknown."""
    assert _found_nothing().due(WorkWait("cq:1:0", "cq:1"), now=101.0)


def test_after_an_answer_that_named_no_run_any_run_named_calls_for_a_claim():
    clock = _found_nothing(WorkWait("cp:4:0"))
    assert not clock.due(WorkWait("cp:4:0"), now=110.0)
    assert clock.due(SEVENTH, now=110.0)


@pytest.mark.parametrize("found", [True, None], ids=["took-a-run", "failed"])
def test_after_a_claim_that_took_a_run_or_failed_a_host_claims_every_five_seconds(found):
    """Until a claim finds nothing: more may be queued, and what failed is unknown."""
    clock = EnvironmentClaimClock()
    clock.sending(SEVENTH, now=100.0)
    clock.answered(found=found)
    assert not clock.due(SEVENTH, now=100.0 + POLL_INTERVAL_S - 0.1)
    assert clock.due(SEVENTH, now=100.0 + POLL_INTERVAL_S)


def test_without_a_wait_answer_a_host_claims_every_five_seconds():
    """Before its first wait, or after one failed: nothing says what was announced."""
    for clock in (_found_nothing(), _found_nothing(None)):
        assert not clock.due(None, now=100.0 + POLL_INTERVAL_S - 0.1)
        assert clock.due(None, now=100.0 + POLL_INTERVAL_S)
    # A claim sent without one settles nothing, whatever the next answer says.
    assert _found_nothing(None).due(SEVENTH, now=100.0 + POLL_INTERVAL_S)


def test_an_idle_hosts_polls_claim_on_announcements_and_once_a_minute(monkeypatch):
    now = [100.0]
    claims: list[tuple[float, bool]] = []

    def claim(**kwargs: Any) -> bool:
        claims.append((now[0], kwargs["cleanup_orphans"]))
        return False

    monkeypatch.setattr(environment_tests.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(environment_tests, "claim_and_execute", claim)
    worker = environment_tests.EnvironmentTestWorker("http://control", object())
    for instant, answer in ((100.0, SEVENTH), (106.0, SEVENTH), (130.0, EIGHTH), (136.0, EIGHTH)):
        now[0] = instant
        worker.poll("credential", None, answer)
        if worker._thread is not None:
            worker._thread.join(1)
    now[0] = 100.0 + BACKSTOP_INTERVAL_S
    worker.poll("credential", None, EIGHTH)
    worker._thread.join(1)
    worker.close()
    # Before, each of these five polls claimed.
    assert claims == [(100.0, True), (130.0, False), (100.0 + BACKSTOP_INTERVAL_S, True)]


def test_each_environment_poll_is_given_the_claim_loops_last_wait_answer(service, monkeypatch):
    _identity, _process_backend, _released = service
    backend = sandbox.ContainerBackend(image="img")
    monkeypatch.setattr(backend, "preflight", lambda **_kw: None)
    monkeypatch.setattr(
        backend, "version_stamp", lambda: {"sandbox_image_digest": "sha256:" + "a" * 64}
    )
    answers = [WorkWait("t1", "cp:2"), WorkWait("t2", "cp:3"), WorkWait("t3", "cp:3")]
    claims = {"n": 0}
    polled: list[WorkWait | None] = []

    def claim(**_kwargs: Any) -> None:
        claims["n"] += 1
        if claims["n"] == 3:
            runner_stop.STOPPING.set()

    class _Worker:
        busy = False

        def __init__(self, _base_url: str, _backend: Any, **_kwargs: Any) -> None:
            pass

        def poll(self, _credential: str, _attestation: Any = None, answer: Any = None) -> None:
            polled.append(answer)

        def close(self) -> None:
            pass

    monkeypatch.setattr(host_service, "claim_payload", claim)
    monkeypatch.setattr(host_service, "wait_for_work", lambda **_kw: answers.pop(0))
    monkeypatch.setattr("cloud_agent_host.environment_tests.EnvironmentTestWorker", _Worker)

    served = host_service.run_forever(
        base_url="http://control",
        worker_id="runner-a",
        backend=backend,
        host="host-a",
        spawn_turn=lambda _p: LaunchResult(LAUNCH_STARTED, None),
        tick_s=1.0,
    )
    assert served == 0
    assert polled == [None, WorkWait("t1", "cp:2"), WorkWait("t2", "cp:3")]
