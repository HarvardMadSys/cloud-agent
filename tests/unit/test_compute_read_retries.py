"""How soon a failed read of a server is repeated: a server without a recent read stays closed."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.unit.test_compute_reconcile import NOW, harness

from cloud_agent.domain.compute import OBSERVATION_FRESH_SECONDS
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.providers.compute import compute_config


async def _waits(h, code: str, tries: int = 7) -> list[float]:
    h.provider.inspect.side_effect = ProviderError(code, "no answer", retryable=True)
    waits = []
    for _ in range(tries):
        h.operation["state"] = "running"
        await h.reconciler.execute(h.operation)
        assert h.operation["state"] == "waiting"
        waits.append(h.repository.finish_operation.await_args.kwargs["retry_after_seconds"])
    return waits


@pytest.mark.asyncio
async def test_reads_go_on_at_their_usual_interval_while_a_provider_does_not_answer(monkeypatch):
    h = harness(monkeypatch, kind="inspect", identified=True)
    waits = await _waits(h, "temporarily_unavailable")
    assert waits == [30, 60, 120, 120, 120, 120, 120]


@pytest.mark.asyncio
async def test_a_provider_that_limits_requests_is_asked_less_and_less_often(monkeypatch):
    h = harness(monkeypatch, kind="inspect", identified=True)
    assert await _waits(h, "rate_limited") == [30, 60, 120, 240, 480, 600, 600]


@pytest.mark.asyncio
@pytest.mark.parametrize("interval", [30, 300])
async def test_the_longest_wait_follows_the_observation_interval(monkeypatch, interval):
    monkeypatch.setattr(compute_config, "observation_seconds", lambda: interval)
    h = harness(monkeypatch, kind="inspect", identified=True)
    waits = await _waits(h, "temporarily_unavailable")
    assert waits[-1] == interval <= OBSERVATION_FRESH_SECONDS


@pytest.mark.asyncio
async def test_other_operations_keep_the_longer_waits(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    assert (await _waits(h, "temporarily_unavailable"))[-1] == 600


@pytest.mark.asyncio
@pytest.mark.parametrize(("sent", "longest"), [(True, 120), (False, 600)])
async def test_an_extension_that_was_sent_is_read_as_often_as_the_server(
    monkeypatch, sent, longest
):
    """No other read of the server runs while it waits."""
    h = harness(monkeypatch, kind="extend", identified=True)
    h.operation["parameters"] = {
        "target_expires_at": (NOW + timedelta(days=2)).isoformat(),
        "reason": "renewal",
    }
    h.operation["result"] = {"extension_requested": sent}
    assert (await _waits(h, "temporarily_unavailable"))[-1] == longest
    h.operation["result"] = {"extension_requested": sent}
    assert (await _waits(h, "rate_limited"))[-1] == 600
