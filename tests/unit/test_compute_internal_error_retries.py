"""What becomes of an operation whose run an unexpected error or a lost answer cut short."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.unit.test_compute_reconcile import NOW, REF, harness, observed

from cloud_agent.application.compute import compute_reconcile
from cloud_agent.domain.compute import repeats_safely
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import (
    ProviderCapabilities,
    ProviderError,
    ProviderReceipt,
)
from cloud_agent.workers.compute_resources import ComputeResourceWorker


@pytest.fixture
def alerts(monkeypatch) -> list[tuple[str, dict[str, str]]]:
    sent: list[tuple[str, dict[str, str]]] = []

    async def deliver(event, details):
        sent.append((event, details))

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    return sent


def _waits(h) -> list[float | None]:
    return [
        call.kwargs["retry_after_seconds"] for call in h.repository.finish_operation.await_args_list
    ]


@pytest.mark.parametrize(
    ("operation", "repeats"),
    [
        ({"kind": "inspect", "step": "pending"}, True),
        ({"kind": "import", "step": "pending"}, True),
        ({"kind": "extend", "step": "extending"}, True),
        ({"kind": "retire", "step": "releasing"}, True),
        ({"kind": "discard", "step": "releasing"}, True),
        ({"kind": "upgrade", "step": "deploying"}, True),
        ({"kind": "rotate", "step": "stopping_source"}, True),
        ({"kind": "something_new", "step": "pending"}, False),
        # An acquisition: before its create, while that is unresolved, and once it is known.
        ({"kind": "acquire", "step": "pending"}, True),
        ({"kind": "acquire", "step": "acquiring", "result": {"unresolved_creates": 1}}, False),
        ({"kind": "acquire", "step": "acquiring", "result": {"resolved_external_id": "x"}}, True),
        ({"kind": "acquire", "step": "resource_identified", "result": {"resource_ref": {}}}, True),
        ({"kind": "acquire", "step": "waiting_for_heartbeat"}, True),
    ],
)
def test_only_an_unresolved_create_does_not_repeat(operation, repeats):
    assert repeats_safely(operation) is repeats


@pytest.mark.asyncio
async def test_a_read_that_keeps_failing_unexpectedly_goes_on_and_alerts_once(monkeypatch, alerts):
    h = harness(monkeypatch, kind="inspect", identified=True)
    save = h.repository.observe_allocation.side_effect
    h.repository.observe_allocation.side_effect = RuntimeError("secret-looking detail")
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    for _ in range(8):
        await worker.execute_claimed(h.operation)
        assert h.operation["state"] == "waiting"

    assert _waits(h) == [30, 60, 120, 120, 120, 120, 120, 120]
    assert "secret-looking" not in str(h.repository.finish_operation.await_args_list)
    assert alerts == [
        (
            "compute_operation_failing",
            {"host": "compute-nodeid", "reason": "inspect failed 6 times"},
        )
    ]
    # The server's page says why no new sandbox starts once its last good read is too old.
    recorded = h.repository.record_observation_error.await_args_list
    assert {call.kwargs["message"] for call in recorded} == {"internal_error"}

    h.repository.observe_allocation.side_effect = save
    await worker.execute_claimed(h.operation)
    assert h.operation["state"] == "succeeded"


@pytest.mark.asyncio
async def test_an_operation_that_keeps_failing_unexpectedly_stops_for_attention(
    monkeypatch, alerts
):
    """While it waits with a request outstanding, nothing else on its server can run."""
    h = harness(monkeypatch, kind="extend", identified=True)
    h.operation["result"]["external_pending"] = True
    h.provider.inspect.side_effect = RuntimeError("a bug")
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    for _ in range(5):
        await worker.execute_claimed(h.operation)
        assert h.operation["state"] == "waiting" and alerts == []
    await worker.execute_claimed(h.operation)

    assert h.operation["state"] == "blocked"
    result = h.operation["result"]
    assert result["blocked_reasons"][0]["code"] == "internal_error"
    assert result["external_pending"] is True, "its request may still be outstanding"
    assert [details["reason"] for _, details in alerts] == ["extend failed 6 times"]

    # Retried by an administrator, it has all its tries again.
    await worker.execute_claimed(h.operation)
    assert h.operation["state"] == "waiting"
    assert result["interruptions"]["count"] == 1


def _clock(monkeypatch) -> list[datetime]:
    """The reconciler's clock, moved by changing its only element."""
    clock = [NOW]
    monkeypatch.setattr(compute_reconcile, "_now", lambda: clock[0])
    return clock


@pytest.mark.asyncio
async def test_a_create_that_keeps_failing_unexpectedly_stops_although_it_waits_in_between(
    monkeypatch, alerts
):
    """Each failed create is followed by runs that wait for it to appear."""
    h = harness(monkeypatch)
    clock = _clock(monkeypatch)
    pending = observed(state="pending")
    h.provider.capabilities.return_value = ProviderCapabilities(
        acquisition_modes=("provision",), can_extend=True, can_release=True, can_advance=True
    )
    h.provider.acquire.return_value = ProviderReceipt(
        outcome="pending", resource=REF, observation=pending
    )
    h.provider.inspect.return_value = pending
    creates = []
    settled = [True]

    async def advance(_ref, *, registration, unconfirmed_since, before_create):
        if not settled[0]:
            return False
        await before_create()
        creates.append(unconfirmed_since)
        raise RuntimeError("a bug after the request")

    h.provider.advance = advance
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    for number in range(1, 7):
        settled[0] = True
        await worker.execute_claimed(h.operation)
        assert len(creates) == number
        if number < 6:
            assert h.operation["state"] == "waiting" and alerts == []
            settled[0] = False
            await worker.execute_claimed(h.operation)
            assert h.operation["step"] == "waiting_for_resource"
        clock[0] += timedelta(minutes=11)

    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "internal_error"
    assert [details["reason"] for _, details in alerts] == ["acquire failed 6 times"]


@pytest.mark.asyncio
async def test_refusals_in_between_do_not_start_the_count_again(monkeypatch, alerts):
    h = harness(monkeypatch, kind="upgrade", identified=True)
    busy = ProviderError("temporarily_unavailable", "Try again", retryable=True)
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    h.reconciler._upgrade = AsyncMock(side_effect=[RuntimeError("a bug"), busy] * 6)
    for _ in range(11):
        await worker.execute_claimed(h.operation)

    assert h.operation["state"] == "blocked"
    assert len(alerts) == 1


@pytest.mark.asyncio
async def test_errors_hours_apart_do_not_stop_an_operation(monkeypatch, alerts):
    h = harness(monkeypatch, kind="retire", identified=True)
    clock = _clock(monkeypatch)
    h.reconciler.execute = AsyncMock(side_effect=RuntimeError("a lost connection"))
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    for _ in range(12):
        await worker.execute_claimed(h.operation)
        clock[0] += timedelta(hours=2)

    assert h.operation["state"] == "waiting" and alerts == []
    assert set(_waits(h)) == {30}


@pytest.mark.asyncio
async def test_failures_at_different_steps_count_together(monkeypatch, alerts):
    h = harness(monkeypatch, kind="upgrade", identified=True)
    h.reconciler.execute = AsyncMock(side_effect=RuntimeError("a bug"))
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    for step in ["deploying", "verifying_host"] * 3:
        h.operation["step"] = step
        await worker.execute_claimed(h.operation)

    assert h.operation["state"] == "blocked"
    assert len(alerts) == 1


@pytest.mark.asyncio
async def test_an_error_while_the_failure_is_reported_does_not_keep_it_running(monkeypatch, alerts):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.reconciler.execute = AsyncMock(side_effect=RuntimeError("a bug"))
    h.repository.record_observation_error.side_effect = RuntimeError("the row cannot be written")
    h.repository.get_allocation.side_effect = RuntimeError("the row cannot be read")
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    for _ in range(6):
        await worker.execute_claimed(h.operation)

    assert h.operation["state"] == "blocked"
    assert [details["host"] for _, details in alerts] == ["allocation-a"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "recorded"),
    [(None, True), ("temporarily_unavailable", True), ("credential_invalid", False)],
)
async def test_an_internal_error_keeps_a_reason_that_stops_new_sandboxes(
    monkeypatch, before, recorded
):
    h = harness(monkeypatch, kind="inspect", identified=True)
    h.allocation["observation_error"] = before
    h.reconciler.execute = AsyncMock(side_effect=RuntimeError("a bug"))

    await ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock()).execute_claimed(h.operation)

    assert h.repository.record_observation_error.await_count == int(recorded)
    assert h.operation["state"] == "waiting"


@pytest.mark.asyncio
async def test_a_move_that_cannot_be_stopped_yet_waits_and_is_stopped_at_its_next_error(
    monkeypatch, alerts
):
    """The database may still refuse the writes that stop it."""
    h = harness(monkeypatch, kind="rotate", identified=True)
    error = RuntimeError("the move cannot be read")
    h.reconciler.execute = AsyncMock(side_effect=error)
    stop = AsyncMock(side_effect=[RuntimeError("still failing")] * 4 + [None])
    h.reconciler.rotation.stop_for_attention = stop
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    for number in range(1, 7):
        await worker.execute_claimed(h.operation)
        assert h.operation["state"] == "waiting"
        assert stop.await_count == max(0, number - 2)

    assert _waits(h) == [30, 60, 120, 240, 480, 600]
    assert [details["reason"] for _, details in alerts] == ["rotate failed 6 times"]
    await worker.execute_claimed(h.operation)
    assert stop.await_count == 5
    assert stop.await_args.args == (h.operation, error)
    # The move finished itself; nothing overwrote that.
    assert h.repository.finish_operation.await_count == 6


@pytest.mark.asyncio
async def test_an_operation_that_may_not_repeat_alerts_at_once(monkeypatch, alerts):
    h = harness(monkeypatch)
    h.operation["step"] = "acquiring"
    h.reconciler.execute = AsyncMock(side_effect=RuntimeError("a bug"))

    await ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock()).execute_claimed(h.operation)

    assert h.operation["state"] == "unknown"
    assert [details["reason"] for _, details in alerts] == ["acquire stopped as unknown"]


def _fails(h, kind: str) -> None:
    """Make every run of this kind of operation end in the failure it alerts about."""
    if kind == "discard":
        h.allocation["release_committed_at"] = h.allocation["observed_at"]
        h.provider.release.side_effect = ProviderError("credential_invalid", "refused")
        return
    if kind == "acquire":
        h.operation["step"] = "acquiring"
    if kind == "rotate":
        h.reconciler.rotation.stop_for_attention = AsyncMock(side_effect=RuntimeError("no write"))
    h.reconciler.execute = AsyncMock(side_effect=RuntimeError("a bug"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "quiet_runs", "outcome", "state"),
    [
        ("inspect", 5, "failed 6 times", "waiting"),
        ("rotate", 5, "failed 6 times", "waiting"),
        ("extend", 5, "failed 6 times", "blocked"),
        ("acquire", 0, "stopped as unknown", "unknown"),
        ("discard", 0, "stopped: credential_invalid", "blocked"),
    ],
)
async def test_a_run_cut_short_while_it_alerts_leaves_the_alert_to_the_next(
    monkeypatch, kind, quiet_runs, outcome, state
):
    """A deployment or a lost lease cancels the delivery; nobody has been told then."""
    h = harness(monkeypatch, kind=kind, identified=kind != "acquire")
    _fails(h, kind)
    deliver = AsyncMock(side_effect=[asyncio.CancelledError(), None, None])
    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())
    for _ in range(quiet_runs):
        await worker.execute_claimed(h.operation)
    deliver.assert_not_awaited()

    with suppress(asyncio.CancelledError):
        await worker.execute_claimed(h.operation)
    assert deliver.await_count == 1
    assert h.operation["state"] not in {"blocked", "unknown"}, "nothing would run it again"

    await worker.execute_claimed(h.operation)
    assert deliver.await_count == 2
    assert deliver.await_args.args[1]["reason"] == f"{kind} {outcome}"
    assert h.operation["state"] == state
    if state == "waiting":
        await worker.execute_claimed(h.operation)
        assert deliver.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "quiet_runs", "state"),
    [("extend", 5, "blocked"), ("acquire", 0, "unknown"), ("discard", 0, "blocked")],
)
async def test_a_stop_whose_last_write_fails_alerts_once_and_a_retry_may_alert_again(
    monkeypatch, alerts, kind, quiet_runs, state
):
    h = harness(monkeypatch, kind=kind, identified=kind != "acquire")
    _fails(h, kind)
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())
    for _ in range(quiet_runs):
        await worker.execute_claimed(h.operation)
    finish = h.repository.finish_operation.side_effect
    h.repository.finish_operation.side_effect = RuntimeError("deadlock detected")
    with pytest.raises(RuntimeError, match="deadlock"):
        await worker.execute_claimed(h.operation)
    assert len(alerts) == 1
    h.repository.finish_operation.side_effect = finish

    await worker.execute_claimed(h.operation)
    assert h.operation["state"] == state
    assert len(alerts) == 1

    for _ in range(quiet_runs + 1):
        await worker.execute_claimed(h.operation)
    assert h.operation["state"] == state
    assert len(alerts) == 2


@pytest.mark.asyncio
async def test_a_read_that_fails_again_hours_later_alerts_again(monkeypatch, alerts):
    h = harness(monkeypatch, kind="inspect", identified=True)
    clock = _clock(monkeypatch)
    _fails(h, "inspect")
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    for sent in (1, 2):
        for _ in range(8):
            await worker.execute_claimed(h.operation)
        assert len(alerts) == sent
        clock[0] += timedelta(hours=2)


@pytest.mark.asyncio
async def test_an_extension_interrupted_after_its_request_reads_before_asking_again(monkeypatch):
    h = harness(monkeypatch, kind="extend", identified=True)
    h.provider.extend.side_effect = RuntimeError("the answer was lost in this process")
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    await worker.execute_claimed(h.operation)
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "extending")
    await worker.execute_claimed(h.operation)

    assert (h.operation["state"], h.operation["step"]) == ("waiting", "confirming_extension")
    h.provider.extend.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_restore_whose_answer_was_lost_is_tried_again(monkeypatch):
    h = harness(monkeypatch, kind="upgrade", identified=True)
    h.operation["step"] = "restoring"
    h.reconciler._upgrade = AsyncMock(side_effect=ProviderError("result_unknown", "SSH timed out"))

    await h.reconciler.execute(h.operation)

    assert (h.operation["state"], h.operation["step"]) == ("waiting", "restoring")


@pytest.mark.asyncio
async def test_a_discard_whose_delete_goes_unanswered_backs_off_and_then_stops(monkeypatch, alerts):
    h = harness(monkeypatch, kind="discard", identified=True)
    h.allocation["release_committed_at"] = h.allocation["observed_at"]
    h.provider.release.side_effect = ProviderError("result_unknown", "The DELETE timed out")

    for _ in range(5):
        await h.reconciler.execute(h.operation)
        assert h.operation["state"] == "waiting" and alerts == []
        assert h.operation["result"]["external_pending"] is True
    await h.reconciler.execute(h.operation)

    assert _waits(h)[:5] == [30, 60, 120, 240, 480]
    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "result_unknown"
    assert h.operation["result"]["external_pending"] is True
    assert {call.args[0].external_id for call in h.provider.release.await_args_list} == {
        REF.external_id
    }
    # Each further DELETE followed a read that still showed the node.
    assert h.provider.inspect.await_count >= h.provider.release.await_count
    assert [details["reason"] for _, details in alerts] == ["discard stopped: result_unknown"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("refusal", "code"),
    [
        (ProviderError("permission_denied", "Denied"), "permission_denied"),
        (StorageConflict(ConflictCode.INVALID_OPERATION_STATE), "invalid_operation_state"),
    ],
)
async def test_a_discard_that_stops_alerts_itself(monkeypatch, alerts, refusal, code):
    """The move that gave the node up may be cancelled, and then nothing else reports it."""
    h = harness(monkeypatch, kind="discard", identified=True)
    h.reconciler.rotation.discard = AsyncMock(side_effect=refusal)

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "blocked"
    assert [details["reason"] for _, details in alerts] == [f"discard stopped: {code}"]
