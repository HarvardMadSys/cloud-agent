"""Retirement across real reconciler steps: retention, left-behind containers, the inventory proof.

Split from ``test_compute_reconcile``, whose harness these tests share. They
drive a ``retire`` operation through the reconciler and assert on the provider
requests, the Host's removal requests and the operation's recorded outcome.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from tests.unit.test_compute_reconcile import NOW, REF, TARGET, harness, observed

from cloud_agent.application import compute_reconcile
from cloud_agent.domain.compute import public_operation
from cloud_agent.ports.external.compute_provider import (
    ProviderError,
    ProviderReceipt,
)
from cloud_agent.ports.external.host_bootstrap import HostInventory
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.schemas.compute import RenewalPolicy


@pytest.mark.asyncio
async def test_committed_release_queries_before_replaying_same_immutable_resource(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(release_committed_at=NOW, desired_state="retiring")
    h.operation["result"]["release_requested"] = True
    events = []

    async def inspect(ref):
        events.append(("inspect", ref.external_id))
        return observed()

    async def release(ref, _intent):
        events.append(("release", ref.external_id))
        return ProviderReceipt(
            outcome="confirmed", resource=ref, observation=observed(state="terminated")
        )

    h.provider.inspect.side_effect = inspect
    h.provider.release.side_effect = release
    await h.reconciler.execute(h.operation)
    assert events == [("inspect", REF.external_id), ("release", REF.external_id)]
    assert h.operation["state"] == "succeeded"
    h.repository.begin_retirement.assert_not_awaited()


@pytest.mark.asyncio
async def test_release_of_a_server_the_provider_never_created_finishes_locally(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=False)
    h.allocation.update(
        external_id=None,
        nodes=[],
        hosts=[],
        scope_complete=False,
        observed_at=None,
        observed_state="unknown",
        desired_state="present",
    )

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "succeeded"
    assert h.operation["step"] == "released"
    assert h.allocation["observed_state"] == "absent"
    assert h.allocation["provider_state"] == "not_created"
    h.provider.release.assert_not_awaited()
    h.provider.inspect.assert_not_awaited()
    h.repository.record_inventory.assert_not_awaited()
    h.repository.commit_release.assert_awaited_once()
    observation = h.repository.observe_allocation.await_args.kwargs["observation"]
    assert observation["observed_state"] == "absent"
    assert observation["scope_complete"] is True


@pytest.mark.asyncio
async def test_a_server_never_created_frees_what_its_acquisition_set_aside(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=False)
    h.allocation.update(external_id=None, nodes=[], hosts=[], observed_state="unknown")
    h.provider.release_unacquired.side_effect = ProviderError(
        "temporarily_unavailable", "slow", retryable=True
    )
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"
    h.repository.observe_allocation.assert_not_awaited()

    h.provider.release_unacquired.side_effect = ProviderError("result_unknown", "lost answer")
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] != "succeeded"
    h.repository.observe_allocation.assert_not_awaited()

    h.provider.release_unacquired.side_effect = ProviderError("credential_invalid", "gone")
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "succeeded"
    assert h.provider.release_unacquired.await_args.args[0].allocation_id == h.allocation["id"]


def _marks_absent(h) -> None:
    """Begin the retirement as storage does: the server is no longer wanted."""
    h.repository.begin_retirement.side_effect = lambda **_: h.allocation.update(
        desired_state="absent"
    )


@pytest.mark.asyncio
async def test_a_pending_experiment_without_its_complete_scope_is_not_released(monkeypatch):
    """CloudLab may still place a node for a pending experiment: retiring it
    needs the complete node scope first, rather than releasing it unscanned."""
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(nodes=[], hosts=[], scope_complete=False, observed_state="pending")
    _marks_absent(h)
    h.provider.inspect.return_value = observed(state="pending").model_copy(
        update={"nodes": (), "scope_complete": False}
    )

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "resource_scope_incomplete"
    h.repository.set_admission_hold.assert_not_awaited()
    h.repository.commit_release.assert_not_awaited()
    h.provider.release.assert_not_awaited()


@pytest.fixture
def alerts(monkeypatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def deliver(event, details):
        sent.append((event, details["reason"]))

    monkeypatch.setattr("cloud_agent.application.compute_rotation.deliver_event", deliver)
    return sent


_UNLISTED = observed(state="pending").model_copy(update={"nodes": (), "scope_complete": False})
_WAITS = ("compute_operation_failing", "retire waits: resource_scope_incomplete")


async def _run(h, observation, times: int = 1) -> list[str]:
    """Run the operation while the provider answers so; return the messages it waits with."""
    h.provider.inspect.return_value = observation
    messages = []
    for _ in range(times):
        await h.reconciler.execute(h.operation)
        assert h.operation["state"] == "waiting", h.operation
        messages.append(h.repository.finish_operation.await_args.kwargs["message"])
    return messages


@pytest.mark.asyncio
async def test_a_release_whose_node_list_stays_incomplete_alerts_once_and_goes_on(
    monkeypatch, alerts
):
    """A maintenance at the provider ends; a deleted instance needs an administrator."""
    h = harness(monkeypatch, kind="retire", identified=True)
    _marks_absent(h)
    whole = h.provider.inspect.return_value
    h.bootstrap.inventory.return_value = HostInventory(complete=True)

    early = await _run(h, _UNLISTED, 8)
    assert alerts == []
    assert not any("cancel" in message for message in early)
    late = await _run(h, _UNLISTED, 4)
    assert alerts == [_WAITS]
    assert all("Check the server at the provider" in message for message in late)
    assert all("cancel the release" in message for message in late)
    assert h.operation["result"]["blocked_reasons"] == [
        {"code": "resource_scope_incomplete", "message": late[-1]}
    ]
    waits = [
        call.kwargs["retry_after_seconds"] for call in h.repository.finish_operation.await_args_list
    ]
    assert waits == [30, 60, 120, 240, 480, *[600] * 7]
    h.provider.release.assert_not_awaited()

    h.provider.inspect.return_value = whole
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "succeeded"
    h.provider.release.assert_awaited_once()
    assert alerts == [_WAITS]


@pytest.mark.asyncio
async def test_a_whole_node_list_ends_the_count_of_incomplete_ones(monkeypatch, alerts):
    """A release that waits for retained chats reads the server again and again."""
    h = harness(monkeypatch, kind="retire", identified=True)
    _marks_absent(h)
    whole = h.provider.inspect.return_value
    h.repository.retirement_impact.return_value = {"blocked_reasons": ["retained_groups"]}

    for _ in range(10):
        await _run(h, _UNLISTED)
        assert h.repository.finish_operation.await_args.kwargs["retry_after_seconds"] == 30
        await _run(h, whole, 3)
    assert alerts == []

    # Nine in a row alert, and nine more after a whole list alert again.
    await _run(h, _UNLISTED, 10)
    await _run(h, whole)
    await _run(h, _UNLISTED, 8)
    assert alerts == [_WAITS]
    await _run(h, _UNLISTED, 2)
    assert alerts == [_WAITS, _WAITS]


@pytest.mark.asyncio
async def test_a_whole_node_list_ends_a_mark_left_without_its_count(monkeypatch, alerts):
    """A control plane that does not know the mark ends only the count."""
    h = harness(monkeypatch, kind="retire", identified=True)
    _marks_absent(h)
    whole = h.provider.inspect.return_value
    h.repository.retirement_impact.return_value = {"blocked_reasons": ["retained_groups"]}
    await _run(h, _UNLISTED, 9)
    del h.operation["result"]["incomplete_reads"]

    await _run(h, whole)
    await _run(h, _UNLISTED, 9)

    assert alerts == [_WAITS, _WAITS]


@pytest.mark.asyncio
@pytest.mark.parametrize("before", [8, 9, 20])
async def test_a_release_alerts_from_the_ninth_incomplete_list_until_somebody_was_told(
    monkeypatch, before
):
    """A run cut short while it sends has counted its read already."""
    h = harness(monkeypatch, kind="retire", identified=True)
    _marks_absent(h)
    h.operation["result"]["incomplete_reads"] = before
    h.provider.inspect.return_value = _UNLISTED
    deliver = AsyncMock(side_effect=[asyncio.CancelledError(), None])
    monkeypatch.setattr("cloud_agent.application.compute_rotation.deliver_event", deliver)

    with pytest.raises(asyncio.CancelledError):
        await h.reconciler.execute(h.operation)
    await _run(h, _UNLISTED, 3)

    assert deliver.await_count == 2
    assert deliver.await_args.args[1]["reason"] == _WAITS[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("granted", [True, False])
async def test_a_sent_extension_is_settled_although_the_node_list_is_incomplete(
    monkeypatch, granted
):
    """The release of the server waits behind it, and only the release needs the list."""
    h = harness(monkeypatch, kind="extend", identified=True)
    h.allocation["desired_state"] = "absent"
    h.provider.extend.side_effect = ProviderError("result_unknown", "The answer was lost")
    await h.reconciler.execute(h.operation)
    assert (h.operation["state"], h.operation["result"]["external_pending"]) == ("waiting", True)
    unlisted = observed(state="pending").model_copy(update={"nodes": (), "scope_complete": False})
    h.provider.inspect.return_value = unlisted

    await h.reconciler.execute(h.operation)
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "confirming_extension")
    assert h.repository.record_observation_error.await_args.kwargs["message"] == (
        "resource_scope_incomplete"
    )
    if granted:
        h.provider.inspect.return_value = unlisted.model_copy(update={"expires_at": TARGET})
    else:
        monkeypatch.setattr(compute_reconcile, "_now", lambda: NOW + timedelta(minutes=11))
    await h.reconciler.execute(h.operation)

    assert (h.operation["state"], h.operation["step"]) == (
        ("succeeded", "extended") if granted else ("blocked", "extension_unconfirmed")
    )
    assert h.operation["result"]["external_pending"] is False
    h.provider.extend.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_sent_extension_is_not_confirmed_by_a_server_with_another_node(monkeypatch):
    h = harness(monkeypatch, kind="extend", identified=True)
    h.allocation["desired_state"] = "absent"
    h.provider.extend.side_effect = ProviderError("result_unknown", "The answer was lost")
    await h.reconciler.execute(h.operation)
    whole = observed(state="pending", expires=TARGET)
    other = whole.nodes[0].model_copy(update={"instance_identity": "another-node"})
    h.provider.inspect.return_value = whole.model_copy(
        update={"nodes": (other,), "scope_complete": False}
    )

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    assert [reason["code"] for reason in h.operation["result"]["blocked_reasons"]] == [
        "resource_identity_changed"
    ]


@pytest.mark.asyncio
async def test_a_read_that_fails_is_no_whole_node_list(monkeypatch, alerts):
    h = harness(monkeypatch, kind="retire", identified=True)
    _marks_absent(h)
    await _run(h, _UNLISTED, 8)
    h.provider.inspect.side_effect = ProviderError("provider_unavailable", "down", retryable=True)
    await _run(h, _UNLISTED, 2)
    assert alerts == []
    h.provider.inspect.side_effect = None
    await _run(h, _UNLISTED, 2)
    assert alerts == [_WAITS]


@pytest.mark.asyncio
async def test_a_committed_release_is_not_said_to_be_cancellable(monkeypatch, alerts):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(release_committed_at=NOW, desired_state="absent")
    h.operation["result"].update(release_requested=True, external_pending=True)
    unread = observed().model_copy(update={"nodes": (), "scope_complete": False})

    message = (await _run(h, unread, 9))[-1]

    assert alerts == [_WAITS]
    assert "cancel" not in message
    assert "remove the server by force" in message
    assert public_operation(h.operation, release_committed=True)["allowed_actions"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["inspect", "extend"])
async def test_other_operations_of_a_server_being_released_only_wait_for_the_node_list(
    monkeypatch, alerts, kind
):
    h = harness(monkeypatch, kind=kind, identified=True)
    h.allocation["desired_state"] = "absent"

    messages = await _run(h, _UNLISTED, 12)

    assert alerts == []
    assert len(set(messages)) == 1
    h.provider.extend.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failed_server_without_its_complete_scope_stops_for_attention(monkeypatch):
    """A failed experiment never lists its nodes, so waiting for them would hide the refusal."""
    h = harness(monkeypatch, kind="retire", identified=True)
    _marks_absent(h)
    h.provider.inspect.return_value = observed(state="failed").model_copy(
        update={"nodes": (), "scope_complete": False}
    )

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "resource_scope_incomplete"
    h.repository.set_admission_hold.assert_not_awaited()
    h.provider.release.assert_not_awaited()


@pytest.mark.asyncio
async def test_incomplete_scope_still_blocks_release_of_an_identified_server(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.repository.retirement_impact.return_value = {"blocked_reasons": ["unmanaged_scope"]}

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "waiting"
    assert h.operation["step"] == "waiting_for_retention"
    h.repository.commit_release.assert_not_awaited()
    h.provider.release.assert_not_awaited()


@pytest.mark.asyncio
async def test_precommit_terminal_retire_skips_impossible_retention_wait(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.provider.inspect.return_value = observed(state="terminated")
    h.repository.retirement_impact.return_value = {"blocked_reasons": ["retained_groups_present"]}

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "succeeded"
    assert h.operation["step"] == "released"
    assert h.operation["result"]["external_pending"] is False
    h.repository.begin_retirement.assert_awaited_once()
    h.repository.retirement_impact.assert_not_awaited()
    h.repository.record_inventory.assert_not_awaited()
    h.repository.commit_release.assert_awaited_once()
    h.provider.release.assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_settles_retirement_already_observed_terminal(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(desired_state="absent", observed_state="terminated")

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "succeeded"
    assert h.operation["step"] == "released"
    h.commands._require_managed.assert_not_called()
    h.repository.begin_retirement.assert_not_awaited()
    h.repository.commit_release.assert_awaited_once()
    h.provider.inspect.assert_not_awaited()
    h.provider.release.assert_not_awaited()


def _left_behind_container():
    return {
        "sandbox_id": "asbx_moved",
        "generation": 1,
        "container_id": "container-old",
        "origin_thread_id": "athr_moved",
        "running": False,
    }


def _left_behind(h, *, removal=None):
    """A Host holding one stopped container its moved group left behind."""
    container = _left_behind_container()
    h.sandbox_manager.list_sandboxes = AsyncMock(side_effect=[[container], []])
    h.sandbox_manager.discard_sandbox_deletion = AsyncMock(side_effect=removal)
    authorized = {key: container[key] for key in container if key != "running"}
    h.repository.authorize_superseded_removals = AsyncMock(
        return_value=[{**authorized, "request_id": "superseded-recorded"}]
    )
    h.repository.record_superseded_removal = AsyncMock()
    # The durable count follows what was confirmed.
    h.repository.superseded_removals = AsyncMock(
        side_effect=lambda **_: h.repository.record_superseded_removal.await_count
    )
    h.bootstrap.inventory.return_value = HostInventory(complete=True)

    def receipt(_thread_id, payload):
        return {
            "request_id": payload["request_id"],
            "container_id": payload["expected_container_id"],
            "deleted": True,
        }

    if removal is None:
        h.sandbox_manager.discard_sandbox_deletion.side_effect = receipt
    return container


@pytest.mark.asyncio
async def test_release_removes_what_moved_groups_left_behind_then_releases(monkeypatch):
    """The Host still holds the stopped container of a group that moved away.

    Nobody has written to that chat since, so the group is still ``cold``:
    its container goes anyway, and the release goes on.
    """
    h = harness(monkeypatch, kind="retire", identified=True)
    container = _left_behind(h)

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "succeeded"
    assert h.operation["step"] == "released"
    assert h.operation["result"]["superseded_removed"] == 1
    h.repository.authorize_superseded_removals.assert_awaited_once_with(
        host="compute-nodeid", containers=[container], operation_id=h.operation["id"]
    )
    thread_id, payload = h.sandbox_manager.discard_sandbox_deletion.await_args.args
    assert thread_id == "athr_moved"
    # Sent under the request id the authorization recorded.
    assert payload == {
        "request_id": "superseded-recorded",
        "generation": 1,
        "expected_container_id": "container-old",
        "sandbox_id": "asbx_moved",
    }
    h.repository.record_superseded_removal.assert_awaited_once_with(
        request_id="superseded-recorded"
    )
    h.bootstrap.inventory.assert_awaited_once()
    h.repository.commit_release.assert_awaited_once()
    h.provider.release.assert_awaited_once()


@pytest.mark.asyncio
async def test_release_stops_the_runner_before_reading_the_inventory(monkeypatch):
    """A refused runner restarting under its policy would leave self-tests to count."""
    h = harness(monkeypatch, kind="retire", identified=True)
    h.bootstrap.inventory.return_value = HostInventory(complete=True)
    order = Mock()
    order.attach_mock(h.bootstrap.quiesce, "quiesce")
    order.attach_mock(h.bootstrap.inventory, "inventory")
    h.bootstrap.quiesce.return_value = 1

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "succeeded"
    assert [name for name, *_ in order.mock_calls] == ["quiesce", "inventory"]
    assert h.operation["result"]["inventory"] == [
        {
            "node_id": h.allocation["nodes"][0]["id"],
            "probes_removed": 1,
            "complete": True,
            "retained_containers": 0,
            "unknown_containers": 0,
            "orphan_state": False,
            "blocked_reasons": [],
        }
    ]


@pytest.mark.asyncio
async def test_a_refused_inventory_keeps_what_the_node_showed(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.bootstrap.inventory.return_value = HostInventory(
        complete=True,
        retained_containers=1,
        blocked_reasons=("retained_containers_present",),
    )

    await h.reconciler.execute(h.operation)

    # Something is there: nothing changes it by waiting, so it needs attention.
    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "inventory_not_empty"
    (scan,) = h.operation["result"]["inventory"]
    assert scan["retained_containers"] == 1
    assert scan["blocked_reasons"] == ["retained_containers_present"]
    h.repository.commit_release.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_inventory_the_store_no_longer_accepts_stops_the_release(monkeypatch):
    """The node list changed since it was read: the release stops before anything is released."""
    h = harness(monkeypatch, kind="retire", identified=True)
    h.bootstrap.inventory.return_value = HostInventory(complete=True)
    h.repository.record_inventory.return_value = False

    await h.reconciler.execute(h.operation)

    h.repository.record_inventory.assert_awaited_once()
    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "resource_state_conflict"
    h.repository.commit_release.assert_not_awaited()
    h.provider.release.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_inventory_that_could_not_be_read_is_read_again(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.bootstrap.inventory.return_value = HostInventory(
        complete=False, blocked_reasons=("host_inventory_unavailable",)
    )

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["inventory"][0]["blocked_reasons"] == [
        "host_inventory_unavailable"
    ]
    h.repository.commit_release.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_runner_that_could_not_be_stopped_is_never_inventoried(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.bootstrap.quiesce.side_effect = ProviderError(
        "host_quiesce_failed", "The releasing Host's runner could not be stopped", retryable=True
    )

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "waiting"
    h.bootstrap.inventory.assert_not_awaited()
    h.repository.commit_release.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_release_that_never_stops_the_runner_alerts_once_and_goes_on(monkeypatch, alerts):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.bootstrap.inventory.return_value = HostInventory(complete=True)
    failed = ProviderError("host_quiesce_failed", "Start Docker there", retryable=True)
    unreachable = ProviderError("ssh_connection_failed", "No answer", retryable=True)
    told = ("compute_operation_failing", "retire waits: host_quiesce_failed")

    async def runs(error: ProviderError, times: int) -> None:
        h.bootstrap.quiesce.side_effect = error
        for _ in range(times):
            await h.reconciler.execute(h.operation)
            assert h.operation["state"] == "waiting"
            assert h.operation["result"]["blocked_reasons"][0]["message"] == str(error)

    await runs(failed, 5)
    assert alerts == []
    await runs(failed, 4)
    assert alerts == [told]
    # Another reason in between starts the count again.
    await runs(unreachable, 1)
    await runs(failed, 5)
    assert alerts == [told]
    await runs(failed, 2)
    assert alerts == [told, told]

    h.bootstrap.quiesce.side_effect = None
    h.bootstrap.quiesce.return_value = 0
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "succeeded"
    assert alerts == [told, told]


@pytest.mark.asyncio
async def test_release_records_that_it_stops_runners_before_the_first_stop(monkeypatch):
    """A stop whose answer is lost still ends cancellation: the record comes first."""
    h = harness(monkeypatch, kind="retire", identified=True)
    order = Mock()
    order.attach_mock(h.repository.checkpoint_operation, "checkpoint")
    order.attach_mock(h.bootstrap.quiesce, "quiesce")
    h.bootstrap.quiesce.side_effect = ProviderError(
        "result_unknown", "The node's answer was lost", retryable=True
    )

    await h.reconciler.execute(h.operation)

    stopping = [
        name
        for name, _args, kwargs in order.mock_calls
        if name == "quiesce" or (kwargs.get("result") or {}).get("runners_stopping")
    ]
    assert stopping[:2] == ["checkpoint", "quiesce"]
    assert h.operation["result"]["runners_stopping"] is True
    assert "cancel" not in public_operation(h.operation)["allowed_actions"]


@pytest.mark.asyncio
async def test_release_keeps_a_container_still_needed_and_stops_for_attention(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    _left_behind(h)
    h.repository.authorize_superseded_removals.return_value = []

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "retained_groups_present"
    h.sandbox_manager.discard_sandbox_deletion.assert_not_awaited()
    h.repository.commit_release.assert_not_awaited()
    h.provider.release.assert_not_awaited()


@pytest.mark.asyncio
async def test_release_never_offers_a_running_container_for_removal(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    container = _left_behind(h)
    container["running"] = True
    h.repository.authorize_superseded_removals.return_value = []

    await h.reconciler.execute(h.operation)

    h.repository.authorize_superseded_removals.assert_awaited_once_with(
        host="compute-nodeid", containers=[], operation_id=h.operation["id"]
    )
    h.sandbox_manager.discard_sandbox_deletion.assert_not_awaited()
    assert h.operation["state"] == "blocked"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [0, 503])
async def test_a_removal_that_does_not_answer_is_retried_as_the_same_request(monkeypatch, status):
    h = harness(monkeypatch, kind="retire", identified=True)
    _left_behind(h, removal=SandboxManagerError(status, "unavailable"))

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == (
        "superseded_container_not_removed"
    )
    h.repository.commit_release.assert_not_awaited()
    h.repository.record_superseded_removal.assert_not_awaited()
    first = h.sandbox_manager.discard_sandbox_deletion.await_args.args[1]["request_id"]
    assert first == "superseded-recorded"

    h.operation.update(state="running", step="pending")
    h.sandbox_manager.list_sandboxes.side_effect = None
    h.sandbox_manager.list_sandboxes.return_value = [_left_behind_container()]
    await h.reconciler.execute(h.operation)
    assert h.sandbox_manager.discard_sandbox_deletion.await_args.args[1]["request_id"] == first


@pytest.mark.asyncio
async def test_a_removal_whose_answer_was_lost_is_confirmed_before_release(monkeypatch):
    """The Host removed it, but the answer never arrived: nothing lists it any more."""
    h = harness(monkeypatch, kind="retire", identified=True)
    _left_behind(h, removal=SandboxManagerError(0, "unavailable"))

    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"

    def receipt(_thread_id, payload):
        return {
            "request_id": payload["request_id"],
            "container_id": payload["expected_container_id"],
            "deleted": True,
        }

    h.operation.update(state="running", step="pending")
    h.sandbox_manager.list_sandboxes.side_effect = None
    h.sandbox_manager.list_sandboxes.return_value = []
    h.sandbox_manager.discard_sandbox_deletion.side_effect = receipt
    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "succeeded"
    assert h.operation["result"]["superseded_removed"] == 1
    assert h.repository.authorize_superseded_removals.await_args.kwargs["containers"] == []
    first, second = h.sandbox_manager.discard_sandbox_deletion.await_args_list
    assert first.args[1]["request_id"] == second.args[1]["request_id"] == "superseded-recorded"
    h.repository.record_superseded_removal.assert_awaited_once_with(
        request_id="superseded-recorded"
    )


@pytest.mark.asyncio
async def test_removals_confirmed_before_another_fails_still_count(monkeypatch):
    """A of two is confirmed, B gets no answer; once B goes too, both count."""
    h = harness(monkeypatch, kind="retire", identified=True)
    first = _left_behind_container()
    second = {**first, "sandbox_id": "asbx_other", "container_id": "container-other"}
    _left_behind(h)
    h.repository.authorize_superseded_removals.return_value = [
        {
            **{k: v for k, v in c.items() if k != "running"},
            "request_id": "superseded-" + c["sandbox_id"],
        }
        for c in (first, second)
    ]
    answers = iter([None, SandboxManagerError(503, "busy")])

    def removal(_thread_id, payload):
        answer = next(answers, None)
        if answer is not None:
            raise answer
        return {
            "request_id": payload["request_id"],
            "container_id": payload["expected_container_id"],
            "deleted": True,
        }

    h.sandbox_manager.list_sandboxes = AsyncMock(return_value=[first, second])
    h.sandbox_manager.discard_sandbox_deletion = AsyncMock(side_effect=removal)

    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["superseded_removed"] == 1

    h.operation.update(state="running", step="pending")
    h.repository.authorize_superseded_removals.return_value = [
        h.repository.authorize_superseded_removals.return_value[1]
    ]
    h.sandbox_manager.list_sandboxes = AsyncMock(side_effect=[[second], []])
    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "succeeded"
    assert h.operation["result"]["superseded_removed"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 410])
async def test_a_host_refusing_the_removal_stops_the_release_for_attention(monkeypatch, status):
    h = harness(monkeypatch, kind="retire", identified=True)
    _left_behind(h, removal=SandboxManagerError(status, "refused"))

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    h.repository.commit_release.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "receipt",
    [
        {"deleted": False},
        {"deleted": True, "container_id": "container-other"},
        {"deleted": True, "request_id": "another-request"},
    ],
)
async def test_an_unconfirmed_removal_does_not_count_as_one(monkeypatch, receipt):
    h = harness(monkeypatch, kind="retire", identified=True)

    def answer(_thread_id, payload):
        return {
            "request_id": payload["request_id"],
            "container_id": payload["expected_container_id"],
            **receipt,
        }

    _left_behind(h, removal=answer)

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    h.repository.record_superseded_removal.assert_not_awaited()
    h.repository.commit_release.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_container_still_there_after_removal_still_blocks_the_release(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    container = _left_behind(h)
    h.sandbox_manager.list_sandboxes.side_effect = [[container], [container]]

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "retained_groups_present"
    h.repository.commit_release.assert_not_awaited()


@pytest.mark.asyncio
async def test_committed_release_waits_if_provider_already_processing_it(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(release_committed_at=NOW, desired_state="retiring")
    h.operation["result"]["release_requested"] = True
    h.provider.inspect.return_value = observed(state="pending")
    await h.reconciler.execute(h.operation)
    h.provider.release.assert_not_awaited()
    assert h.operation["state"] == "waiting"


@pytest.mark.asyncio
async def test_committed_release_polls_terminating_without_manifest_until_terminal(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(release_committed_at=NOW, desired_state="absent")
    h.operation["result"]["release_requested"] = True
    original_nodes = deepcopy(h.allocation["nodes"])
    # CloudLab loses a complete manifest while the experiment is terminating.
    h.provider.inspect.side_effect = [
        observed(state="pending").model_copy(update={"scope_complete": False, "nodes": ()}),
        observed(state="terminated").model_copy(update={"scope_complete": False, "nodes": ()}),
    ]
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["external_pending"]
    assert h.allocation["nodes"] == original_nodes
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "succeeded"
    assert not h.operation["result"]["external_pending"]
    h.provider.release.assert_not_awaited()
    h.repository.begin_retirement.assert_not_awaited()


@pytest.mark.asyncio
async def test_retirement_waiting_does_not_stop_previously_enabled_renewal(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(
        desired_state="retiring",
        expires_at=NOW + timedelta(minutes=10),
        policy=RenewalPolicy(enabled=True, reason="Preserve retained sessions").model_dump(),
    )
    h.repository.list_operations.return_value = [
        {**h.operation, "state": "waiting", "step": "waiting_for_retention"}
    ]
    await h.reconciler.schedule()
    h.commands.extend.assert_awaited_once()
    args = h.commands.extend.await_args
    assert args.args[0] == h.allocation["id"]
    assert args.args[1].reason == "Preserve retained sessions"
    assert args.kwargs["actor"] == "compute-renewal"
