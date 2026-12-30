"""Workers read the saved settings on every pass and hand them to the store."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from prometheus_client import CollectorRegistry
from tests.support.storage import partial_storage

from cloud_agent import settings
from cloud_agent.api import worker
from cloud_agent.application.compute import compute_autoscale
from cloud_agent.deployment import operational_health
from cloud_agent.metrics import turns
from cloud_agent.schemas.workers import WorkerClaimAttestation, WorkerClaimRequest
from cloud_agent.workers import recovery_maintenance


async def test_the_queue_monitor_reads_the_alert_age_on_every_pass(monkeypatch):
    saved: dict[str, float] = {"queue_alert_after_s": 300.0}
    passes = 0

    async def tick(_seconds: float) -> None:
        nonlocal passes
        passes += 1
        if passes == 2:
            saved["queue_alert_after_s"] = 45.0
        if passes > 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(operational_health, "number_setting", lambda key: saved.get(key, 1.0))
    monkeypatch.setattr(
        operational_health, "asyncio", SimpleNamespace(sleep=tick, timeout=asyncio.timeout)
    )
    store = SimpleNamespace(
        queue_health=AsyncMock(return_value={"queued": 0, "unavailable": 0, "running": 0})
    )
    with pytest.raises(asyncio.CancelledError):
        await operational_health.monitor_queue(partial_storage(host_pool=store))

    ages = [call.kwargs["queue_alert_after_s"] for call in store.queue_health.await_args_list]
    assert ages == [300.0, 45.0]


async def test_every_look_at_the_queue_reads_the_cap_on_running_turns(monkeypatch):
    """The status owners are shown, and the metrics' reads, one of which has the cap on queued ones."""
    saved = {"turns.max_running_per_user": 0, "turns.max_queued_per_user": 20}
    exceptions = Mock(return_value=False)
    for module in (operational_health, turns):
        monkeypatch.setattr(module, "integer_setting", saved.__getitem__)
        monkeypatch.setattr(module, "running_turn_exceptions_may_exist", exceptions)
    monkeypatch.setattr(turns, "READ_TTL_S", 0.0)
    store = SimpleNamespace(
        queue_health=AsyncMock(return_value={"queued": 0, "unavailable": 0, "running": 0}),
        read_deployment=AsyncMock(side_effect=RuntimeError("only what is asked matters")),
        read_background_queues=AsyncMock(return_value=()),
        pool_usage=Mock(),
    )
    reader = operational_health.QueueStatusReader(ttl_seconds=0)
    metrics = turns.DeploymentMetrics(partial_storage(metrics=store), CollectorRegistry())
    for cap, exist in ((0, False), (2, True)):
        saved["turns.max_running_per_user"] = cap
        saved["turns.max_queued_per_user"] = cap + 5
        exceptions.return_value = exist
        await reader.status(partial_storage(host_pool=store))
        await metrics.refresh()

    for read in (store.queue_health, store.read_deployment):
        assert [
            (call.kwargs["max_running_turns_per_user"], call.kwargs["running_turn_exceptions"])
            for call in read.await_args_list
        ] == [(0, False), (2, True)]
    assert [call.kwargs for call in store.read_background_queues.await_args_list] == [
        {"max_queued_turns_per_user": 5},
        {"max_queued_turns_per_user": 7},
    ]


async def test_goal_scheduling_passes_the_saved_goal_settings_on_every_sweep(monkeypatch):
    saved: dict[str, float] = {
        "goals.arm_after_seconds": 120.0,
        "goals.stalled_after_seconds": 1800.0,
    }

    async def two_passes(_interval: float, repair_goals: Any, _sweep: Any, *, wake: Any) -> None:
        await repair_goals()
        saved["goals.arm_after_seconds"] = 30.0
        await repair_goals()

    monkeypatch.setattr(recovery_maintenance, "number_setting", saved.__getitem__)
    monkeypatch.setattr(recovery_maintenance, "run_every", two_passes)
    goals = SimpleNamespace(
        sweep_goal_scheduling=AsyncMock(return_value={"rearmed": [], "stalled": []})
    )

    await recovery_maintenance.run_conversation_advance(
        SimpleNamespace(goals=goals), github_app=None, owners=None
    )

    assert [call.kwargs for call in goals.sweep_goal_scheduling.await_args_list] == [
        {"arm_after_seconds": 120.0, "stalled_after_seconds": 1800.0},
        {"arm_after_seconds": 30.0, "stalled_after_seconds": 1800.0},
    ]


async def test_every_claim_reads_the_cap_on_running_turns(monkeypatch):
    saved = {"turns.max_running_per_user": 0}
    monkeypatch.setattr(settings, "integer_setting", saved.__getitem__)
    claim_job = AsyncMock(return_value=None)
    store = SimpleNamespace(attempt_commands=SimpleNamespace(claim_job=claim_job))

    for cap in (0, 2):
        saved["turns.max_running_per_user"] = cap
        answer = await worker.worker_claim(
            WorkerClaimRequest(worker_id="w1", attestation=WorkerClaimAttestation()),
            claiming_host={"host": "runner-a", "credential_hash": "hash"},
            store=store,
            app_credentials=None,
            owners=None,
            signal=None,
        )
        assert answer is None

    caps = [call.kwargs["max_running_turns_per_user"] for call in claim_job.await_args_list]
    assert caps == [0, 2]


async def test_every_autoscaling_pass_reads_the_cap_on_running_turns(monkeypatch):
    class ObservedError(Exception):
        """Ends the pass once it has asked for its observation."""

    saved = {"turns.max_running_per_user": 0}
    monkeypatch.setattr(compute_autoscale, "integer_setting", saved.__getitem__)
    observe = AsyncMock(side_effect=ObservedError)
    autoscaler = compute_autoscale.CloudLabAutoscaler(
        store=partial_storage(
            compute_resources=SimpleNamespace(
                get_cloudlab_autoscaling=AsyncMock(return_value={"policy": {}, "runtime": {}})
            ),
            host_pool=SimpleNamespace(autoscaling_observation=observe),
        ),
        expected_deployment_sha="deployment-sha",
    )
    for cap in (0, 2):
        saved["turns.max_running_per_user"] = cap
        with pytest.raises(ObservedError):
            await autoscaler.reconcile()

    caps = [call.kwargs["max_running_turns_per_user"] for call in observe.await_args_list]
    assert caps == [0, 2]
