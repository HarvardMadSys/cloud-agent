"""CloudLab placement: a server takes an experiment only once CloudLab places a node in it.

CloudLab accepts an experiment, then fails it within a minute when other projects
have reserved its type's free nodes. Such an experiment is deleted, its type
skipped by that acquisition for an hour, and the next preferred type submitted.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from tests.unit.test_compute_reconcile import NODE, NOW, harness

from cloud_agent.application.compute.compute_acquisition import picks_node_type
from cloud_agent.application.compute.compute_creation_progress import BOOT_LIMIT
from cloud_agent.ports.external.compute_provider import (
    NodeObservation,
    ProviderError,
    ProviderReceipt,
    ResourceObservation,
    ResourceRef,
)
from cloud_agent.providers.compute.chameleon import ChameleonProvider
from cloud_agent.providers.compute.cloudlab import CloudLabProvider

PREFERRED = {"project": "research", "node_types": ["c6525-25g", "c6620"]}
UNPLACED_ID = "f47eb2a4-a0ac-4656-80da-8a638d2d263c"
PLACED_ID = "6a1f3e0c-4b8d-4f1a-9c2e-0d6b7e8f9a10"


def _chosen(node_type: str, external_id: str) -> ResourceRef:
    """The experiment an acquisition submitted for one of its preferred types."""
    return ResourceRef(
        external_id=external_id, config={**PREFERRED, "bindings": {"phystype": node_type}}
    )


def _seen(ref: ResourceRef, state: str, *, nodes: tuple[NodeObservation, ...] = ()):
    return ResourceObservation(
        ref=ref,
        state=state,
        raw_state=state,
        observed_at=NOW,
        lease_known=True,
        nodes=nodes,
        scope_complete=bool(nodes),
    )


def _preferring(monkeypatch):
    """A new server whose node type CloudLab picks from a preference list."""
    h = harness(monkeypatch)
    h.allocation["configuration"] = deepcopy(PREFERRED)
    # No read has shown a node of a new server yet.
    h.allocation["nodes"] = []
    # As CloudLab's own: it accepts an experiment before it places it, and lists its experiments.
    h.provider.capabilities.return_value = h.provider.capabilities.return_value.model_copy(
        update={"places_after_accepting": True, "lists_resources": True}
    )
    return h


def test_only_a_provider_that_places_after_accepting_picks_from_the_preference_list():
    """CloudLab accepts an experiment before it places it; Chameleon refuses at once."""
    allocation = {
        "mode": "provision",
        "management_mode": "manage",
        "configuration": deepcopy(PREFERRED),
    }
    cloudlab = CloudLabProvider(api_url=lambda: "", resolver=AsyncMock())
    chameleon = ChameleonProvider(resolver=AsyncMock())
    assert picks_node_type(allocation, cloudlab)
    assert not picks_node_type(allocation, chameleon)
    chosen = {**allocation, "configuration": _chosen("c6620", PLACED_ID).config}
    assert not picks_node_type(chosen, cloudlab)


@pytest.mark.asyncio
async def test_an_experiment_cloudlab_cannot_place_is_deleted_and_the_next_type_tried(
    monkeypatch,
):
    """CloudLab accepts an experiment, then fails it within a minute when other
    projects have reserved its type's free nodes. The server never takes that
    identity: the experiment is deleted and the next preferred type submitted."""
    h = _preferring(monkeypatch)
    unplaced = _chosen("c6525-25g", UNPLACED_ID)
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=unplaced)
    h.provider.inspect.return_value = _seen(unplaced, "failed")
    h.provider.release.return_value = ProviderReceipt(
        outcome="confirmed", resource=unplaced, observation=_seen(unplaced, "terminated")
    )
    await h.reconciler.execute(h.operation)

    assert h.provider.release.await_args.args[0].external_id == UNPLACED_ID
    h.repository.observe_allocation.assert_not_awaited()
    assert h.allocation["external_id"] is None
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "pending")
    # Removed, not nulled: a release looks for the key itself.
    assert h.repository.checkpoint_operation.await_args.kwargs["drop"] == (
        "resource_ref",
        "external_id",
        "release_evidence",
    )
    assert "resource_ref" not in h.operation["result"]
    assert "external_id" not in h.operation["result"]
    assert h.operation["result"]["unplaced_node_types"] == [
        {"node_type": "c6525-25g", "at": NOW.isoformat()}
    ]
    finish = h.repository.finish_operation.await_args.kwargs
    assert finish["retry_after_seconds"] == 5
    assert "Trying c6620 next." in finish["message"]

    # The next run submits again, past the type CloudLab could not place.
    placed = _chosen("c6620", PLACED_ID)
    h.operation["state"] = "running"
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=placed)
    h.provider.inspect.return_value = _seen(placed, "pending", nodes=(NODE,))
    await h.reconciler.execute(h.operation)
    assert h.provider.acquire.await_args.args[0].skip_node_types == ("c6525-25g",)
    assert h.allocation["external_id"] == PLACED_ID
    assert h.allocation["configuration"]["bindings"] == {"phystype": "c6620"}
    assert h.operation["step"] == "waiting_for_resource"


@pytest.mark.asyncio
async def test_a_new_experiment_stays_off_the_server_until_cloudlab_places_it(monkeypatch):
    h = _preferring(monkeypatch)
    submitted = _chosen("c6525-25g", PLACED_ID)
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=submitted)
    h.provider.inspect.return_value = _seen(submitted, "pending")
    await h.reconciler.execute(h.operation)

    h.repository.observe_allocation.assert_not_awaited()
    assert h.allocation["external_id"] is None
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "awaiting_placement")
    # The operation keeps its identity, so releasing the server deletes it.
    assert h.operation["result"]["resource_ref"]["external_id"] == PLACED_ID
    assert h.operation["result"]["external_pending"] is True
    finish = h.repository.finish_operation.await_args.kwargs
    assert finish["retry_after_seconds"] == 15
    assert finish["message"] == "Waiting for CloudLab to place a c6525-25g node."

    h.operation["state"] = "running"
    h.provider.inspect.return_value = _seen(submitted, "pending", nodes=(NODE,))
    await h.reconciler.execute(h.operation)
    h.provider.acquire.assert_awaited_once()
    assert h.allocation["external_id"] == PLACED_ID
    assert h.operation["step"] == "waiting_for_resource"


@pytest.mark.asyncio
async def test_an_experiment_cloudlab_never_places_gives_way_to_the_next_type(monkeypatch):
    h = _preferring(monkeypatch)
    submitted = _chosen("c6525-25g", UNPLACED_ID)
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=submitted)
    h.provider.inspect.return_value = _seen(submitted, "pending")
    await h.reconciler.execute(h.operation)
    assert h.operation["step"] == "awaiting_placement"
    h.operation["result"]["boot_waited_seconds"] = BOOT_LIMIT.total_seconds()
    h.provider.release.return_value = ProviderReceipt(
        outcome="confirmed", resource=submitted, observation=_seen(submitted, "terminated")
    )

    h.operation["state"] = "running"
    await h.reconciler.execute(h.operation)

    assert h.provider.release.await_args.args[0].external_id == UNPLACED_ID
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "pending")
    assert "Trying c6620 next." in h.repository.finish_operation.await_args.kwargs["message"]


@pytest.mark.asyncio
async def test_a_rejected_delete_of_an_unplaced_experiment_is_confirmed_by_its_absence(
    monkeypatch,
):
    """CloudLab answered one such DELETE with 400 while it removed the experiment itself."""
    h = _preferring(monkeypatch)
    unplaced = _chosen("c6525-25g", UNPLACED_ID)
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=unplaced)
    h.provider.inspect.side_effect = [
        _seen(unplaced, "failed"),
        ProviderError("resource_visibility_unknown", "Experiment is not visible"),
    ]
    h.provider.release.side_effect = ProviderError(
        "request_rejected", "CloudLab rejected the request"
    )
    await h.reconciler.execute(h.operation)

    assert (h.operation["state"], h.operation["step"]) == ("waiting", "pending")
    assert [entry["node_type"] for entry in h.operation["result"]["unplaced_node_types"]] == [
        "c6525-25g"
    ]
    assert "resource_ref" not in h.operation["result"]


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded", [True, False], ids=["recorded", "of-the-version-before"])
async def test_an_experiment_gone_before_it_was_seen_placed_gives_way_to_the_next_type(
    monkeypatch, recorded
):
    """CloudLab removes an experiment it failed on its own. One gone before this
    acquisition saw its failure was never placed either; waiting on it would
    hold the server on an identity nothing can confirm."""
    h = _preferring(monkeypatch)
    submitted = _chosen("c6525-25g", UNPLACED_ID)
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=submitted)
    h.provider.inspect.return_value = _seen(submitted, "pending")
    await h.reconciler.execute(h.operation)
    assert h.operation["step"] == "awaiting_placement"

    h.operation["state"] = "running"
    if not recorded:
        del h.operation["result"]["shown_to"]
    h.provider.inspect.side_effect = ProviderError(
        "resource_visibility_unknown", "CloudLab cannot confirm this experiment's existence"
    )
    h.provider.release.return_value = ProviderReceipt(outcome="unknown", resource=submitted)
    await h.reconciler.execute(h.operation)

    assert h.provider.release.await_args.args[0].external_id == UNPLACED_ID
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "pending")
    assert [entry["node_type"] for entry in h.operation["result"]["unplaced_node_types"]] == [
        "c6525-25g"
    ]
    assert "resource_ref" not in h.operation["result"]
    h.repository.observe_allocation.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_unplaced_experiment_still_shown_is_deleted_again_before_the_next_type(
    monkeypatch,
):
    h = _preferring(monkeypatch)
    unplaced = _chosen("c6525-25g", UNPLACED_ID)
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=unplaced)
    h.provider.inspect.return_value = _seen(unplaced, "failed")
    h.provider.release.return_value = ProviderReceipt(outcome="unknown", resource=unplaced)
    await h.reconciler.execute(h.operation)

    assert (h.operation["state"], h.operation["step"]) == ("waiting", "releasing_unplaced")
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "release_pending"
    assert h.operation["result"]["resource_ref"]["external_id"] == UNPLACED_ID
    assert h.repository.finish_operation.await_args.kwargs["retry_after_seconds"] == 30

    h.operation["state"] = "running"
    h.provider.release.return_value = ProviderReceipt(
        outcome="confirmed", resource=unplaced, observation=_seen(unplaced, "terminated")
    )
    await h.reconciler.execute(h.operation)
    assert h.provider.acquire.await_count == 1
    assert h.provider.release.await_count == 2
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "pending")
    assert "resource_ref" not in h.operation["result"]
    h.repository.observe_allocation.assert_not_awaited()


@pytest.mark.asyncio
async def test_with_every_preferred_type_unplaced_this_hour_nothing_is_submitted(monkeypatch):
    h = _preferring(monkeypatch)
    h.operation["result"]["unplaced_node_types"] = [
        {"node_type": "c6525-25g", "at": (NOW - timedelta(minutes=50)).isoformat()},
        {"node_type": "c6620", "at": (NOW - timedelta(minutes=10)).isoformat()},
    ]
    await h.reconciler.execute(h.operation)

    h.provider.acquire.assert_not_awaited()
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "pending")
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "capacity_unavailable"
    finish = h.repository.finish_operation.await_args.kwargs
    assert finish["retry_after_seconds"] == 300
    assert f"tried again at {NOW + timedelta(minutes=10):%H:%M} UTC" in finish["message"]


@pytest.mark.asyncio
async def test_a_type_not_placed_over_an_hour_ago_is_tried_again(monkeypatch):
    h = _preferring(monkeypatch)
    h.operation["result"]["unplaced_node_types"] = [
        {"node_type": "c6525-25g", "at": (NOW - timedelta(minutes=61)).isoformat()},
        {"node_type": "c6620", "at": (NOW - timedelta(minutes=5)).isoformat()},
    ]
    submitted = _chosen("c6525-25g", PLACED_ID)
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=submitted)
    h.provider.inspect.return_value = _seen(submitted, "pending")
    await h.reconciler.execute(h.operation)
    assert h.provider.acquire.await_args.args[0].skip_node_types == ("c6620",)
    assert h.operation["step"] == "awaiting_placement"


@pytest.mark.asyncio
async def test_an_explicit_node_type_that_fails_still_fails_the_acquisition(monkeypatch):
    """Only a type picked from the preferences gives way to the next one."""
    h = _preferring(monkeypatch)
    h.allocation["configuration"]["bindings"] = {"phystype": "r6525"}
    pinned = ResourceRef(external_id=UNPLACED_ID, config=h.allocation["configuration"])
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=pinned)
    h.provider.inspect.return_value = _seen(pinned, "failed")
    h.provider.release.return_value = ProviderReceipt(
        outcome="confirmed", resource=pinned, observation=_seen(pinned, "terminated")
    )
    await h.reconciler.execute(h.operation)

    assert h.allocation["external_id"] == UNPLACED_ID
    assert h.operation["state"] == "failed"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "resource_failed"


@pytest.mark.asyncio
async def test_a_server_added_with_a_fixed_type_stops_when_its_experiment_is_not_shown(
    monkeypatch,
):
    """Nothing comes after it, so an administrator decides; Retry reads it again."""
    h = _preferring(monkeypatch)
    submitted = _chosen("c6525-25g", UNPLACED_ID)
    h.allocation["configuration"] = submitted.config
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=submitted)
    h.provider.inspect.side_effect = ProviderError("resource_visibility_unknown", "Not shown")
    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    h.provider.release.assert_not_awaited()

    h.operation["state"] = "running"
    h.provider.inspect.side_effect = None
    h.provider.inspect.return_value = _seen(submitted, "pending", nodes=(NODE,))
    await h.reconciler.execute(h.operation)
    assert h.operation["step"] == "waiting_for_resource"
