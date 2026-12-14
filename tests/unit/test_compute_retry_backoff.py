"""A compute operation refused for a retryable reason backs off, and an upgrade a newer release replaced ends quietly.

On staging a Host's sandbox manager could not be reached for days. Each host
upgrade retried every 30 s (up to 1,171 times, each an SSH readiness check and
a provider inspection), logged ``compute_operation_needs_attention`` on every
try, and when the next deploy replaced it, was marked blocked with "The Host
bundle does not match the running control-plane release", which was not why
it waited. Now a run of refusals with the same code at the same step doubles
its wait from 30 s up to ten minutes and is logged once, and an upgrade a newer
release replaced is cancelled with its own reason kept.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import pytest
from tests.unit.test_compute_reconcile import RELEASE, _arm_upgrade, harness

from cloud_agent.application import compute_reconcile
from cloud_agent.application.compute_setup import HostRelease
from cloud_agent.ports.external.compute_provider import ProviderError

_EVENT = "compute_operation_needs_attention"


def _refuse(h, *errors: ProviderError) -> None:
    """Make each execution of the upgrade raise the next error in turn."""
    h.reconciler._upgrade = AsyncMock(side_effect=list(errors))


def _waits(h) -> list[float | None]:
    return [
        call.kwargs["retry_after_seconds"] for call in h.repository.finish_operation.await_args_list
    ]


def _unreachable() -> ProviderError:
    return ProviderError(
        "sandbox_manager_unreachable",
        "The control plane cannot reach the Host sandbox manager",
        retryable=True,
    )


@pytest.mark.asyncio
async def test_a_retryable_refusal_doubles_its_wait_up_to_ten_minutes(monkeypatch, caplog):
    h = harness(monkeypatch, identified=True)
    _arm_upgrade(monkeypatch, h)
    h.operation["step"] = "verifying_host"
    _refuse(h, *[_unreachable() for _ in range(7)])

    with caplog.at_level(logging.WARNING, logger=compute_reconcile.__name__):
        for _ in range(7):
            await h.reconciler.execute(h.operation)

    assert _waits(h) == [30, 60, 120, 240, 480, 600, 600]
    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["retry_streak"] == {
        "code": "sandbox_manager_unreachable",
        "step": "verifying_host",
        "count": 7,
    }
    warned = [r for r in caplog.records if r.getMessage() == _EVENT]
    assert len(warned) == 1, "logged once for the run, not on every retry"
    assert (warned[0].reason, warned[0].kind, warned[0].step) == (
        "sandbox_manager_unreachable",
        "upgrade",
        "verifying_host",
    )


@pytest.mark.asyncio
async def test_a_new_reason_or_step_starts_again_at_thirty_seconds(monkeypatch, caplog):
    h = harness(monkeypatch, identified=True)
    _arm_upgrade(monkeypatch, h)
    h.operation["step"] = "verifying_host"
    stale = ProviderError("host_stale", "The Host heartbeat is stale", retryable=True)
    _refuse(h, _unreachable(), _unreachable(), stale, stale, stale, stale)

    with caplog.at_level(logging.WARNING, logger=compute_reconcile.__name__):
        for _ in range(4):
            await h.reconciler.execute(h.operation)
        h.operation["step"] = "waiting_for_heartbeat"
        for _ in range(2):
            await h.reconciler.execute(h.operation)

    assert _waits(h) == [30, 60, 30, 60, 30, 60]
    reasons = [(r.reason, r.step) for r in caplog.records if r.getMessage() == _EVENT]
    assert reasons == [
        ("sandbox_manager_unreachable", "verifying_host"),
        ("host_stale", "verifying_host"),
        ("host_stale", "waiting_for_heartbeat"),
    ]


@pytest.mark.asyncio
async def test_an_unknown_deployment_outcome_backs_off_the_same_way(monkeypatch):
    h = harness(monkeypatch, identified=True)
    _arm_upgrade(monkeypatch, h)
    h.operation["step"] = "deploying"
    dropped = [
        ProviderError("result_unknown", "The connection dropped", retryable=True) for _ in range(3)
    ]
    _refuse(h, *dropped)

    for _ in range(3):
        await h.reconciler.execute(h.operation)

    assert _waits(h) == [30, 60, 120]
    assert h.operation["state"] == "waiting"
    assert h.operation["step"] == "deploying"


@pytest.mark.asyncio
async def test_a_capacity_recheck_keeps_its_own_interval(monkeypatch):
    h = harness(monkeypatch, identified=True)
    _arm_upgrade(monkeypatch, h)
    full = [ProviderError("capacity_unavailable", "No node free", retryable=True) for _ in range(3)]
    _refuse(h, *full)

    for _ in range(3):
        await h.reconciler.execute(h.operation)

    assert _waits(h) == [300, 300, 300]


@pytest.mark.asyncio
async def test_a_refusal_that_is_not_retried_is_logged_every_time(monkeypatch, caplog):
    h = harness(monkeypatch, identified=True)
    _arm_upgrade(monkeypatch, h)
    _refuse(
        h,
        ProviderError("unsupported_node_count", "One node only"),
        ProviderError("unsupported_node_count", "One node only"),
    )

    with caplog.at_level(logging.WARNING, logger=compute_reconcile.__name__):
        for _ in range(2):
            await h.reconciler.execute(h.operation)

    assert _waits(h) == [None, None]
    assert h.operation["state"] == "blocked"
    assert "retry_streak" not in h.operation["result"]
    assert len([r for r in caplog.records if r.getMessage() == _EVENT]) == 2


@pytest.mark.asyncio
async def test_an_upgrade_a_newer_release_replaced_ends_with_its_own_reason(monkeypatch, caplog):
    h = harness(monkeypatch, identified=True)
    _arm_upgrade(monkeypatch, h)
    h.operation["step"] = "verifying_host"
    _refuse(h, _unreachable())
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"

    newer = HostRelease(
        sha="b" * 40, digest=RELEASE.digest, bundle=RELEASE.bundle, path=RELEASE.path
    )
    monkeypatch.setattr(compute_reconcile, "load_control_plane_host_release", lambda: newer)
    del h.reconciler._upgrade  # the real one again
    h.bootstrap.deploy = AsyncMock()
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=compute_reconcile.__name__):
        await h.reconciler.execute(h.operation)

    assert (h.operation["state"], h.operation["step"]) == ("cancelled", "superseded")
    finished = h.repository.finish_operation.await_args.kwargs
    assert finished["message"].startswith("A newer control-plane release replaced this update")
    assert h.operation["result"]["superseded_by"] == newer.sha
    # Why it was still waiting is kept, not replaced by a release mismatch.
    assert h.operation["result"]["blocked_reasons"] == [
        {
            "code": "sandbox_manager_unreachable",
            "message": "The control plane cannot reach the Host sandbox manager",
        }
    ]
    assert not [r for r in caplog.records if r.getMessage() == _EVENT]
    h.bootstrap.deploy.assert_not_awaited()
    h.repository.advance_host_release.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_release_beside_the_control_plane_still_blocks_the_upgrade(monkeypatch):
    h = harness(monkeypatch, identified=True)
    _arm_upgrade(monkeypatch, h)
    monkeypatch.setattr(compute_reconcile, "load_control_plane_host_release", lambda: None)

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "automatic_release_mismatch"
