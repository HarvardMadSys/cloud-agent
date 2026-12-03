"""How long an idle host waits for work, and sleeps when a wait fails.

Each wait, and each sleep after a failed one, lasts a random half to all of the
host's interval. Never longer, so whatever the control plane cannot signal is
still found within the interval; and random, so hosts released together, by a
control plane that restarted or a listener that reconnected, do not go on
claiming together at every interval after. The claim loop's use of the wait is
in ``test_runner_host_service.py``.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host import claimed_job
from cloud_agent_host.service import host_service

if TYPE_CHECKING:
    import pytest


def _draws(monkeypatch: pytest.MonkeyPatch, values: list[float]) -> list[tuple[float, float]]:
    """Make the jitter return ``values`` in turn; return the bounds each draw used."""
    drawn: list[tuple[float, float]] = []

    def uniform(low: float, high: float) -> float:
        drawn.append((low, high))
        return values[len(drawn) - 1]

    monkeypatch.setattr(host_service.random, "uniform", uniform)
    return drawn


def test_a_failed_wait_sleeps_its_interval_and_starts_over(monkeypatch):
    sleeps: list[float] = []
    asked: list[tuple[str | None, float]] = []
    answers: list[Any] = [
        host_service.WorkWait("token-1"),
        claimed_job.ClaimUnreachable("connection reset"),
        host_service.WorkWait("token-2"),
    ]

    def wait(**kwargs: Any) -> host_service.WorkWait:
        asked.append((kwargs["since"], kwargs["timeout_s"]))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(time, "sleep", sleeps.append)
    monkeypatch.setattr(host_service, "wait_for_work", wait)
    drawn = _draws(monkeypatch, [1.0, 0.6, 0.9])
    waiter = host_service._WorkWaiter(base_url="http://control", interval_s=5.0)
    held: list[host_service.WorkWait | None] = []

    for _ in range(3):
        waiter.wait("cred")
        held.append(waiter.answer)
    # The last answer is what the environment poll reads; a failure leaves none.
    assert held == [host_service.WorkWait("token-1"), None, host_service.WorkWait("token-2")]
    # The token is dropped with the failure: a control plane that restarted
    # meanwhile answers a missing one at once rather than waiting it out.
    assert asked == [(None, 5.0), ("token-1", 3.0), (None, 4.5)]
    assert drawn == [(0.5, 1.0)] * 3, "a half to all of the interval, drawn for every wait"
    # As long as the wait it replaces: hosts whose waits failed together, as
    # they do when the control plane restarts, do not come back together.
    assert sleeps == [3.0], "only the failure falls back to sleeping"


def test_a_wait_lasts_a_random_half_to_all_of_the_interval():
    """Never longer, so what the control plane cannot signal is found as before."""
    lengths = [host_service._jittered(5.0) for _ in range(500)]
    assert min(lengths) >= 2.5 and max(lengths) <= 5.0
    assert max(lengths) - min(lengths) > 1.0, "hosts released together spread out"
