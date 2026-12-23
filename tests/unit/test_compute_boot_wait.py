"""How long an acquisition waits for a server its provider never shows ready."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.unit.test_compute_reconcile import NOW, REF, harness, observed

from cloud_agent.application.compute_creation_progress import BOOT_LIMIT, boot_overdue
from cloud_agent.ports.external.compute_provider import ProviderReceipt

pytestmark = pytest.mark.asyncio


def _booting(monkeypatch, *, requested_ago: timedelta, pool: bool = False, **result):
    """An acquisition whose server was requested that long ago and is still pending."""
    h = harness(monkeypatch, identified=True)
    h.allocation["autoscaling_owned"] = pool
    h.operation["step"] = "waiting_for_resource"
    h.operation["result"] = {
        "submitted_at": (NOW - requested_ago).isoformat(),
        "resource_ref": REF.model_dump(mode="json"),
        **result,
    }
    h.provider.inspect.return_value = observed(state="pending")
    return h


def _reason(h) -> str:
    return h.operation["result"]["blocked_reasons"][0]["code"]


async def test_the_limit_counts_from_the_request_not_from_when_the_server_was_added(monkeypatch):
    """A server can wait hours for capacity before anything is requested."""
    h = _booting(monkeypatch, requested_ago=timedelta(minutes=20), pool=True)
    h.operation["created_at"] = NOW - timedelta(hours=14)
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"
    h.provider.release.assert_not_awaited()
    assert not boot_overdue({"result": {}}, NOW)


async def test_a_server_that_was_ready_is_not_given_up_for_a_restart(monkeypatch):
    h = _booting(monkeypatch, requested_ago=timedelta(hours=14), pool=True)
    h.provider.inspect.return_value = observed()
    # Ready, but its Host could not be deployed.
    h.bootstrap.deploy.return_value = h.bootstrap.deploy.return_value.model_copy(
        update={"ready": False, "blocked_reasons": ("host_deployment_failed",)}
    )
    await h.reconciler.execute(h.operation)
    assert _reason(h) == "host_deployment_failed"

    # A retry finds it restarting.
    h.operation["state"] = "running"
    h.provider.inspect.return_value = observed(state="pending")
    await h.reconciler.execute(h.operation)

    assert (h.operation["state"], h.operation["step"]) == ("waiting", "waiting_for_resource")
    h.provider.release.assert_not_awaited()


async def test_a_release_that_has_begun_is_finished_though_the_server_became_ready(monkeypatch):
    """Its DELETE may still take effect, so no Host may be deployed there."""
    h = _booting(monkeypatch, requested_ago=BOOT_LIMIT, pool=True)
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


async def test_a_release_confirmed_by_a_later_read_still_says_why(monkeypatch):
    h = _booting(monkeypatch, requested_ago=BOOT_LIMIT, pool=True)
    h.operation["step"] = "releasing_failed"
    h.provider.inspect.return_value = observed(state="terminated")
    await h.reconciler.execute(h.operation)
    h.provider.release.assert_not_awaited()
    assert (h.operation["state"], _reason(h)) == ("failed", "resource_failed")
    message = h.repository.finish_operation.await_args.kwargs["message"]
    assert message == "CloudLab did not make this server ready within 2 hours; it was released"


async def test_a_retry_after_the_limit_starts_the_wait_again(monkeypatch):
    h = _booting(monkeypatch, requested_ago=BOOT_LIMIT)
    await h.reconciler.execute(h.operation)
    assert (h.operation["state"], _reason(h)) == ("blocked", "boot_timeout")
    diagnostic = h.operation["result"]["provider_diagnostic"]
    assert diagnostic["provider_reason_code"] == "boot_timeout"
    h.provider.release.assert_not_awaited()

    h.operation["state"] = "running"
    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["blocked_reasons"] == []
    assert not boot_overdue(h.operation, NOW + BOOT_LIMIT - timedelta(seconds=1))
    assert boot_overdue(h.operation, NOW + BOOT_LIMIT)
