"""An unanswered create waits to be identified instead of stopping as unknown.

On staging CloudLab took over its 60-second read limit to answer four creates
in a row. Each left the acquisition ``unknown`` until an administrator listed
the account's experiments, confirmed nothing was created, removed the server
and added it again. A provider whose recovery can tell a create that never
happened from one in flight now keeps the acquisition waiting: recovery adopts
the create or, once it is known absent, the worker sends it again. A provider
without that recovery still stops as ``unknown``.
"""

from __future__ import annotations

import pytest
from tests.unit.test_compute_reconcile import NOW, REF, harness, observed

from cloud_agent.domain.compute import autoscaling_acquire_can_cancel
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import (
    AcquisitionResolution,
    ProviderCapabilities,
    ProviderError,
    ProviderReceipt,
)


def recovering(monkeypatch):
    h = harness(monkeypatch)
    h.provider.capabilities.return_value = ProviderCapabilities(
        acquisition_modes=("attach", "provision"),
        can_extend=True,
        can_release=True,
        recovers_unanswered_create=True,
    )
    h.provider.acquire.return_value = ProviderReceipt(outcome="unknown")
    return h


@pytest.mark.asyncio
async def test_an_unanswered_create_waits_and_cannot_be_cancelled(monkeypatch):
    h = recovering(monkeypatch)
    h.allocation.update(autoscaling_owned=True, nodes=[], hosts=[], scope_complete=False)

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "waiting"
    assert h.operation["step"] == "acquiring"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "create_unconfirmed"
    assert h.operation["result"]["unresolved_creates"] == 1
    # Counted before the provider was called, so a stop mid-create counts it.
    assert h.provider.acquire.await_args.args[1].unresolved_creates == 1
    assert h.operation["result"]["submitted_at"] == NOW.isoformat()
    # The create may have happened: cancelling would leave it running unseen.
    assert h.operation["result"]["external_pending"] is True
    assert not autoscaling_acquire_can_cancel(h.operation, h.allocation)


@pytest.mark.asyncio
async def test_recovery_still_unsure_keeps_waiting_without_a_second_create(monkeypatch):
    h = recovering(monkeypatch)
    await h.reconciler.execute(h.operation)
    await h.reconciler.execute(h.operation)

    h.provider.acquire.assert_awaited_once()
    intent = h.provider.recover_acquire.await_args.args[0]
    assert (intent.submitted_at, intent.unresolved_creates) == (NOW, 1)
    assert h.operation["state"] == "waiting"


@pytest.mark.asyncio
async def test_a_create_known_never_to_have_happened_is_sent_again(monkeypatch):
    h = recovering(monkeypatch)
    await h.reconciler.execute(h.operation)
    h.provider.recover_acquire.return_value = AcquisitionResolution(outcome="not_created")
    h.provider.acquire.return_value = ProviderReceipt(
        outcome="confirmed", resource=REF, observation=observed(state="pending")
    )

    await h.reconciler.execute(h.operation)

    assert h.provider.acquire.await_count == 2
    assert h.provider.acquire.await_args.args[1].unresolved_creates == 2
    # The second create was answered with its experiment: none is unresolved.
    assert "unresolved_creates" not in h.operation["result"]
    assert h.operation["result"]["resource_ref"]["external_id"] == REF.external_id


@pytest.mark.asyncio
async def test_a_found_create_is_adopted_without_a_second_one(monkeypatch):
    h = recovering(monkeypatch)
    await h.reconciler.execute(h.operation)
    h.provider.recover_acquire.return_value = AcquisitionResolution(
        outcome="pending",
        receipt=ProviderReceipt(
            outcome="pending", resource=REF, observation=observed(state="pending")
        ),
    )

    await h.reconciler.execute(h.operation)

    h.provider.acquire.assert_awaited_once()
    assert h.operation["result"]["resource_ref"]["external_id"] == REF.external_id
    assert h.operation["state"] == "waiting"


@pytest.mark.asyncio
async def test_a_refused_second_create_is_taken_back_but_the_first_still_holds(monkeypatch):
    h = recovering(monkeypatch)
    await h.reconciler.execute(h.operation)
    h.provider.recover_acquire.return_value = AcquisitionResolution(outcome="not_created")
    h.provider.acquire.side_effect = ProviderError(
        "capacity_unavailable", "CloudLab has no matching node capacity", retryable=True
    )

    await h.reconciler.execute(h.operation)

    # The refused create is taken back; the first may still land, so the
    # acquisition stays held.
    assert h.operation["result"]["unresolved_creates"] == 1
    assert h.operation["result"]["external_pending"] is True


@pytest.mark.asyncio
async def test_a_refused_only_create_releases_the_acquisition(monkeypatch):
    h = recovering(monkeypatch)
    h.provider.acquire.side_effect = ProviderError(
        "capacity_unavailable", "CloudLab has no matching node capacity", retryable=True
    )

    await h.reconciler.execute(h.operation)

    assert "unresolved_creates" not in h.operation["result"]
    assert h.operation["result"]["external_pending"] is False


@pytest.mark.asyncio
async def test_a_create_holds_the_acquisition_before_it_is_sent(monkeypatch):
    # A worker that stops mid-create leaves it held, never cancellable.
    h = recovering(monkeypatch)
    held = []

    async def acquire(request, intent):
        held.append(h.operation["result"].get("external_pending"))
        return ProviderReceipt(outcome="unknown")

    h.provider.acquire.side_effect = acquire
    await h.reconciler.execute(h.operation)
    assert held == [True]


@pytest.mark.asyncio
async def test_a_create_sent_after_a_skipped_type_is_marked_as_naming_differently(monkeypatch):
    h = recovering(monkeypatch)
    h.operation["result"]["unplaced_node_types"] = [{"node_type": "c6620", "at": NOW.isoformat()}]
    await h.reconciler.execute(h.operation)
    assert h.operation["result"]["unresolved_names_vary"] is True
    await h.reconciler.execute(h.operation)
    assert h.provider.recover_acquire.await_args.args[0].unresolved_names_vary is True


@pytest.mark.asyncio
async def test_an_identified_create_lifts_the_hold_its_sending_set(monkeypatch):
    h = recovering(monkeypatch)
    h.provider.acquire.return_value = ProviderReceipt(
        outcome="confirmed", resource=REF, observation=observed(state="pending")
    )
    await h.reconciler.execute(h.operation)
    assert "unresolved_creates" not in h.operation["result"]


@pytest.mark.asyncio
async def test_a_resend_blocked_before_submission_keeps_the_earlier_creates_hold(monkeypatch):
    h = recovering(monkeypatch)
    h.allocation.update(autoscaling_owned=True, nodes=[], hosts=[], scope_complete=False)
    await h.reconciler.execute(h.operation)
    h.provider.recover_acquire.return_value = AcquisitionResolution(outcome="not_created")
    h.repository.assert_autoscale_acquire_connections_verified.side_effect = StorageConflict(
        ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED
    )

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["unresolved_creates"] == 1
    assert h.operation["result"]["external_pending"] is True
    assert not autoscaling_acquire_can_cancel(h.operation, h.allocation)
