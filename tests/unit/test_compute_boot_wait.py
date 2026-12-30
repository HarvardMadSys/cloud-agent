"""How long an acquisition waits for a server its provider never shows ready."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.unit.test_compute_reconcile import NOW, REF, harness, observed

from cloud_agent.application.compute import compute_acquisition, compute_steps
from cloud_agent.application.compute.compute_creation_progress import BOOT_LIMIT
from cloud_agent.ports.external.compute_provider import (
    ProviderCapabilities,
    ProviderError,
    ProviderReceipt,
)

pytestmark = pytest.mark.asyncio


def _booting(
    monkeypatch,
    *,
    waited: timedelta,
    looked_ago: timedelta | None = timedelta(0),
    pool: bool = False,
    **result,
):
    """An acquisition whose server is still pending after a wait of that long.

    ``looked_ago`` is None once an administrator retried it.
    """
    h = harness(monkeypatch, identified=True)
    h.allocation["autoscaling_owned"] = pool
    h.operation["step"] = "waiting_for_resource"
    h.operation["result"] = {
        "resource_ref": REF.model_dump(mode="json"),
        "submitted_at": (NOW - timedelta(hours=5)).isoformat(),
        **result,
    }
    if looked_ago is not None:
        h.operation["result"] |= {
            "boot_looked_at": (NOW - looked_ago).isoformat(),
            "boot_waited_seconds": waited.total_seconds(),
        }
    h.provider.inspect.return_value = observed(state="pending")
    h.alerts = AsyncMock()
    monkeypatch.setattr(compute_steps, "deliver_event", h.alerts)
    return h


def _takes_steps(h) -> AsyncMock:
    """The provider boots the server only when asked for the next step, as Chameleon does."""
    h.provider.capabilities.return_value = ProviderCapabilities(
        acquisition_modes=("provision",), can_extend=True, can_release=True, can_advance=True
    )
    h.provider.advance = AsyncMock(return_value=True)
    return h.provider.advance


def _reason(h) -> str:
    return h.operation["result"]["blocked_reasons"][0]["code"]


async def test_time_before_the_request_does_not_count(monkeypatch):
    """A server can wait hours for capacity before anything is requested."""
    h = harness(monkeypatch)
    h.allocation["autoscaling_owned"] = True
    h.operation["created_at"] = NOW - timedelta(hours=14)
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=REF)
    h.provider.inspect.return_value = observed(state="pending")
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["boot_waited_seconds"] == 0
    h.provider.release.assert_not_awaited()


async def test_a_retry_hours_after_the_request_waits_for_the_boot(monkeypatch):
    """It was blocked for another reason, so nothing had asked the provider since."""
    h = _booting(
        monkeypatch,
        waited=timedelta(0),
        looked_ago=None,
        pool=True,
        blocked_reasons=[{"code": "authentication_failed", "message": "Refused"}],
    )
    advance = _takes_steps(h)
    await h.reconciler.execute(h.operation)
    advance.assert_awaited_once()
    assert h.operation["state"] == "waiting"
    h.provider.release.assert_not_awaited()


async def test_time_the_control_plane_was_away_counts_as_ten_minutes_at_most(monkeypatch):
    """A lease started meanwhile, and its instance boots only when the control plane asks."""
    h = _booting(monkeypatch, waited=timedelta(minutes=5), looked_ago=timedelta(hours=3), pool=True)
    advance = _takes_steps(h)
    await h.reconciler.execute(h.operation)
    advance.assert_awaited_once()
    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["boot_waited_seconds"] == 15 * 60
    h.provider.release.assert_not_awaited()


@pytest.mark.parametrize("code", ["rate_limited", "result_unknown"])
async def test_a_boot_step_that_keeps_failing_ends_with_the_limit(monkeypatch, code):
    """The operation backs off to a try every ten minutes, and is claimed a little later."""
    h = _booting(monkeypatch, waited=timedelta(0), pool=True)
    _takes_steps(h).side_effect = ProviderError(code, "No", retryable=code == "rate_limited")
    h.provider.release.return_value = ProviderReceipt(
        outcome="confirmed", resource=REF, observation=observed(state="terminated")
    )
    clock = {"now": NOW}
    monkeypatch.setattr(compute_acquisition, "_now", lambda: clock["now"])
    longest = 0.0
    while h.operation["state"] in {"running", "waiting"} and clock["now"] < NOW + timedelta(days=1):
        h.operation["state"] = "running"
        await h.reconciler.execute(h.operation)
        delay = h.repository.finish_operation.await_args.kwargs["retry_after_seconds"] or 0
        longest = max(longest, delay)
        clock["now"] += timedelta(seconds=delay + 15)
    assert longest == 600
    assert h.operation["state"] == "failed"
    assert BOOT_LIMIT <= clock["now"] - NOW < BOOT_LIMIT + timedelta(minutes=20)


async def test_a_server_that_was_ready_is_not_given_up_for_a_restart(monkeypatch):
    h = _booting(monkeypatch, waited=BOOT_LIMIT - timedelta(minutes=1), pool=True)
    h.provider.inspect.return_value = observed()
    # Ready, but its Host could not be deployed.
    h.bootstrap.deploy.return_value = h.bootstrap.deploy.return_value.model_copy(
        update={"ready": False, "blocked_reasons": ("host_deployment_failed",)}
    )
    await h.reconciler.execute(h.operation)
    assert _reason(h) == "host_deployment_failed"
    assert h.operation["result"]["boot_waited_seconds"] == 0


async def test_a_server_ready_after_all_is_no_longer_marked_as_given_up(monkeypatch):
    """The control plane stopped after it marked the server and before it released it."""
    h = _booting(monkeypatch, waited=BOOT_LIMIT, pool=True, gave_up="boot_timeout")
    h.provider.inspect.return_value = observed()
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "succeeded"
    assert "gave_up" not in h.operation["result"]


async def test_a_server_with_its_host_deployed_is_never_released_for_a_restart(monkeypatch):
    """It booted before. Its registration was refused, and hours later it restarts."""
    h = _booting(monkeypatch, waited=timedelta(0), looked_ago=None, pool=True, deployed=True)
    h.allocation["name"] = "pool-machine"
    h.allocation["hosts"] = []
    await h.reconciler.execute(h.operation)
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "waiting_for_resource")

    # It never comes back: that stops for attention too, and still releases nothing.
    h.operation["state"] = "running"
    h.operation["result"]["boot_waited_seconds"] = BOOT_LIMIT.total_seconds()
    await h.reconciler.execute(h.operation)
    assert (h.operation["state"], _reason(h)) == ("blocked", "boot_timeout")
    h.alerts.assert_awaited_once()
    assert h.alerts.await_args.args[0] == "compute_server_boot_timeout"
    h.provider.release.assert_not_awaited()


async def test_a_release_that_has_begun_is_finished_though_the_server_became_ready(monkeypatch):
    """Its DELETE may still take effect, so no Host may be deployed there."""
    h = _booting(monkeypatch, waited=BOOT_LIMIT, pool=True)
    h.provider.release.return_value = ProviderReceipt(
        outcome="unknown", resource=REF, observation=observed(state="pending")
    )
    await h.reconciler.execute(h.operation)
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "releasing_failed")

    h.operation["state"] = "running"
    h.provider.inspect.return_value = observed()
    h.provider.release.return_value = ProviderReceipt(
        outcome="confirmed", resource=REF, observation=observed(state="terminated")
    )
    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "failed"
    assert h.allocation["observed_state"] == "terminated"
    h.bootstrap.deploy.assert_not_awaited()


async def test_a_release_retried_and_confirmed_by_a_later_read_still_says_why(monkeypatch):
    h = _booting(
        monkeypatch, waited=timedelta(0), looked_ago=None, pool=True, gave_up="boot_timeout"
    )
    h.operation["step"] = "releasing_failed"
    h.provider.inspect.return_value = observed(state="terminated")
    await h.reconciler.execute(h.operation)
    h.provider.release.assert_not_awaited()
    assert (h.operation["state"], _reason(h)) == ("failed", "resource_failed")
    message = h.repository.finish_operation.await_args.kwargs["message"]
    assert message == "CloudLab did not make this server ready within 2 hours; it was released"


async def test_an_administrators_server_stops_with_an_alert_and_what_to_do(monkeypatch):
    h = _booting(monkeypatch, waited=BOOT_LIMIT)
    h.allocation["name"] = "big-machine"
    h.allocation["hosts"] = []
    await h.reconciler.execute(h.operation)
    assert (h.operation["state"], _reason(h)) == ("blocked", "boot_timeout")
    diagnostic = h.operation["result"]["provider_diagnostic"]
    assert diagnostic["provider_reason_code"] == "boot_timeout"
    assert (
        "choose Remove server here and tick that the machine is gone"
        in (h.repository.finish_operation.await_args.kwargs["message"])
    )
    h.provider.release.assert_not_awaited()
    h.alerts.assert_awaited_once_with(
        "compute_server_boot_timeout", {"host": "big-machine", "reason": "not ready after 2 hours"}
    )


async def test_a_replacement_nodes_own_move_alerts_for_it(monkeypatch):
    h = _booting(monkeypatch, waited=BOOT_LIMIT)
    h.operation["parameters"]["rotation_operation_id"] = "move"
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "blocked"
    h.alerts.assert_not_awaited()


async def test_a_retry_after_the_limit_starts_the_wait_again(monkeypatch):
    h = _booting(
        monkeypatch,
        waited=timedelta(0),
        looked_ago=None,
        blocked_reasons=[{"code": "boot_timeout", "message": "Not ready"}],
    )
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["blocked_reasons"] == []
    assert datetime.fromisoformat(h.operation["result"]["boot_looked_at"]) == NOW
    assert h.operation["result"]["boot_waited_seconds"] == 0
