"""An update whose Host does not come back alerts once, and finishes when the Host does."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.unit.test_compute_reconcile import NOW, _arm_upgrade, harness, observed

from cloud_agent.application.compute import compute_reconcile, compute_update_recovery
from cloud_agent.ports.external.host_bootstrap import BootstrapResult
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.shared_protocol import shared_deployment_capability


@pytest.fixture
def update(monkeypatch):
    """An update of an online Host; a test sets what the Host does and lets time pass."""
    h = harness(monkeypatch, identified=True)
    h.release = _arm_upgrade(monkeypatch, h)
    h.host = h.allocation["hosts"][0]
    h.host.update(status="online", capabilities=[])
    h.sent = []

    async def deliver(event, details):
        h.sent.append((event, details["reason"]))

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)

    async def deploy(*_args, **_kwargs):
        h.host["status"] = "offline"
        return BootstrapResult(ready=True, host="cl-test", deployment_sha="c" * 40)

    h.bootstrap.deploy.side_effect = deploy

    async def run(first: int, last: int, every: int = 5) -> None:
        for minute in range(first, last + 1, every):
            now = NOW + timedelta(minutes=minute)
            for module in (compute_reconcile, compute_update_recovery):
                monkeypatch.setattr(module, "_now", lambda now=now: now)
            h.host["last_heartbeat_at"] = now
            h.operation["state"] = "running"
            await h.reconciler.execute(h.operation)

    h.run = run
    return h


@pytest.mark.asyncio
async def test_a_host_that_does_not_come_back_from_its_update_is_reported_once(update):
    await update.run(0, 25)
    assert (update.operation["state"], update.operation["step"]) == (
        "waiting",
        "waiting_for_heartbeat",
    )
    assert update.sent == []
    await update.run(30, 120)
    assert update.sent == [("compute_operation_failing", "upgrade waits: waiting_for_heartbeat")]
    update.bootstrap.deploy.assert_awaited_once()

    # It comes back after all, and nobody has to retry the update.
    update.host.update(
        status="online", capabilities=[shared_deployment_capability(update.release.sha)]
    )
    await update.run(125, 125)
    assert update.operation["state"] == "succeeded"
    assert len(update.sent) == 1


@pytest.mark.asyncio
async def test_an_updated_host_that_is_never_reached_is_reported_once(update, monkeypatch):
    """It sends heartbeats, but its sandbox manager does not answer the control plane."""

    class Unreachable:
        async def health(self):
            raise SandboxManagerError(503, "no answer")

    monkeypatch.setattr(compute_reconcile, "sandbox_manager_for_host", lambda _host: Unreachable())
    update.host["capabilities"] = [shared_deployment_capability(update.release.sha)]
    await update.run(0, 25)
    assert (update.operation["state"], update.sent) == ("waiting", [])
    await update.run(30, 120)
    assert update.sent == [
        ("compute_operation_failing", "upgrade waits: sandbox_manager_unreachable")
    ]


@pytest.mark.parametrize("why", ["waiting_for_heartbeat", "waiting_for_resource"])
@pytest.mark.asyncio
async def test_an_update_that_cannot_begin_is_reported_once(update, why):
    if why == "waiting_for_heartbeat":
        update.host["status"] = "offline"
    else:
        update.provider.inspect.return_value = observed(state="pending")
    await update.run(0, 25)
    assert (update.operation["step"], update.sent) == (why, [])
    await update.run(30, 60)
    assert update.sent == [("compute_operation_failing", f"upgrade waits: {why}")]
    update.bootstrap.deploy.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_wait_after_a_deployment_does_not_count_the_one_before_it(update):
    update.host["status"] = "offline"
    await update.run(0, 25)
    update.host["status"] = "online"
    await update.run(30, 50)
    update.bootstrap.deploy.assert_awaited_once()
    assert (update.operation["step"], update.sent) == ("waiting_for_heartbeat", [])
    await update.run(55, 65)
    assert len(update.sent) == 1


@pytest.mark.asyncio
async def test_time_without_a_control_plane_is_not_counted_as_waiting(update):
    await update.run(0, 5)
    await update.run(300, 300)
    assert update.sent == []
