"""A committed first DELETE does not depend on another provider read.

Uncertain DELETE outcomes still require observation before replay. These
tests drive the reconciler through the durable submission marker and its
error handling, rather than bypassing them with a release helper stub.
"""

from datetime import timedelta

import pytest
from tests.unit.test_compute_reconcile import NOW, REF, harness, observed

from cloud_agent.application.compute import compute_release, compute_steps
from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt


def acknowledged():
    return ProviderReceipt(
        outcome="confirmed",
        resource=REF,
        observation=observed(state="terminated").model_copy(
            update={"raw_state": "delete_acknowledged", "provider_http_status": 204}
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("requested", [None, False])
async def test_first_committed_delete_survives_an_unavailable_read(monkeypatch, requested):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(release_committed_at=NOW, desired_state="absent")
    if requested is not None:
        h.operation["result"]["release_requested"] = requested
    h.provider.inspect.side_effect = ProviderError(
        "temporarily_unavailable", "Read unavailable", retryable=True
    )
    h.provider.release.return_value = acknowledged()

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "succeeded"
    assert h.allocation["observed_state"] == "terminated"
    h.provider.inspect.assert_not_awaited()
    h.provider.release.assert_awaited_once()
    assert h.provider.release.await_args.args[0] == REF
    proof = h.operation["result"]["release_evidence"]
    assert proof["source"] == "delete_acknowledged"
    assert proof["http_status"] == 204
    assert proof["external_id"] == REF.external_id
    assert proof["operation_id"] == h.operation["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["confirmed", "pending", "unknown"])
async def test_post_delete_read_failure_keeps_uncertainty_until_observed(monkeypatch, outcome):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(release_committed_at=NOW, desired_state="absent")
    h.provider.release.return_value = ProviderReceipt(outcome=outcome, resource=REF)
    h.provider.inspect.side_effect = ProviderError(
        "temporarily_unavailable", "Read unavailable", retryable=True
    )

    await h.reconciler.execute(h.operation)

    h.provider.release.assert_awaited_once()
    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["release_requested"] is True
    assert "release_evidence" not in h.operation["result"]
    h.provider.inspect.side_effect = None
    h.provider.inspect.return_value = observed(state="pending")
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"
    assert h.operation["step"] == "confirming_release"
    assert h.provider.release.await_count == 1


@pytest.mark.asyncio
async def test_known_delete_rejection_allows_first_submission_without_read(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(release_committed_at=NOW, desired_state="absent")
    h.provider.inspect.side_effect = ProviderError(
        "temporarily_unavailable", "Read unavailable", retryable=True
    )
    h.provider.release.side_effect = ProviderError(
        "temporarily_unavailable", "Not submitted", retryable=True
    )

    await h.reconciler.execute(h.operation)

    h.provider.release.assert_awaited_once()
    assert h.operation["result"]["release_requested"] is False
    h.provider.release.side_effect = None
    h.provider.release.return_value = acknowledged()
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "succeeded"
    assert h.provider.release.await_count == 2
    h.provider.inspect.assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_delete_exception_requires_observation_before_replay(monkeypatch):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.allocation.update(release_committed_at=NOW, desired_state="absent")
    h.provider.release.side_effect = ProviderError("result_unknown", "Response lost")
    h.provider.inspect.return_value = observed(state="pending")

    await h.reconciler.execute(h.operation)

    h.provider.release.assert_awaited_once()
    assert h.operation["result"]["release_requested"] is True
    h.provider.inspect.assert_not_awaited()
    await h.reconciler.execute(h.operation)
    h.provider.inspect.assert_awaited_once()
    assert h.provider.release.await_count == 1
    assert h.operation["state"] == "waiting"


class _LostDelete:
    """A committed release of a server that the provider still shows, looked at every 30 seconds."""

    def __init__(self, monkeypatch, *, state):
        self.now = NOW
        self.sent = []
        self.alerts = []

        async def deliver(event, details):
            self.alerts.append((event, details["reason"]))

        monkeypatch.setattr(compute_steps, "deliver_event", deliver)
        self.h = harness(monkeypatch, kind="retire", identified=True)
        monkeypatch.setattr(compute_release, "_now", lambda: self.now)
        self.h.allocation.update(release_committed_at=NOW, desired_state="absent")
        self.h.provider.inspect.return_value = observed(state=state)
        self.answer(ProviderError("result_unknown", "Response lost"))

    def answer(self, outcome):
        async def release(ref, _intent):
            self.sent.append((self.now - NOW, ref))
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        self.h.provider.release.side_effect = release

    async def look_for(self, minutes):
        until = self.now + timedelta(minutes=minutes)
        while self.now < until:
            await self.h.reconciler.execute(self.h.operation)
            if self.h.operation["state"] == "blocked":
                return
            self.now += timedelta(seconds=30)


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["failed", "unknown"])
async def test_a_lost_delete_of_a_broken_server_is_sent_again_after_a_wait(monkeypatch, state):
    lost = _LostDelete(monkeypatch, state=state)

    await lost.look_for(5)
    assert len(lost.sent) == 1

    lost.answer(acknowledged())
    await lost.look_for(1)

    assert [ref for _, ref in lost.sent] == [REF, REF]
    assert lost.sent[1][0] >= timedelta(minutes=5)
    assert lost.h.operation["state"] == "succeeded"
    assert lost.h.provider.acquire.await_count == 0
    assert not lost.alerts


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["failed", "pending"])
async def test_a_deletion_that_stays_unconfirmed_alerts_once(monkeypatch, state):
    lost = _LostDelete(monkeypatch, state=state)

    await lost.look_for(29)
    assert not lost.alerts
    await lost.look_for(120)

    ((event, reason),) = lost.alerts
    assert event == "compute_operation_failing"
    assert f"({REF.external_id})" in reason
    assert "delete it if it is still there" in reason
    assert lost.h.operation["state"] == "waiting"
    # A deletion the provider says is under way is not asked for again.
    assert (len(lost.sent) == 1) is (state == "pending")
    waits = [b[0] - a[0] for a, b in zip(lost.sent, lost.sent[1:], strict=False)]
    assert all(wait >= timedelta(minutes=5) for wait in waits)


@pytest.mark.asyncio
async def test_a_refused_second_delete_does_not_stop_the_release(monkeypatch):
    """CloudLab answers 400 while it removes an experiment, which it still shows as failed."""
    lost = _LostDelete(monkeypatch, state="failed")
    await lost.look_for(5)
    lost.answer(ProviderError("request_rejected", "The experiment is being removed"))

    await lost.look_for(2)

    assert len(lost.sent) == 2
    assert (lost.h.operation["state"], lost.h.operation["step"]) == (
        "waiting",
        "confirming_release",
    )
    lost.h.provider.inspect.return_value = observed(state="terminated")
    await lost.look_for(1)
    assert lost.h.operation["state"] == "succeeded"


@pytest.mark.asyncio
async def test_a_second_delete_that_did_not_get_through_keeps_the_release_going(monkeypatch):
    """The first DELETE may still be at work after a 429 to the second."""
    lost = _LostDelete(monkeypatch, state="failed")
    await lost.look_for(5)
    lost.answer(ProviderError("rate_limited", "Too many requests", retryable=True))
    await lost.look_for(2)
    lost.answer(ProviderError("request_rejected", "The experiment is being removed"))
    await lost.look_for(10)

    assert len(lost.sent) >= 3
    assert lost.h.operation["result"]["release_requested"] is True
    assert (lost.h.operation["state"], lost.h.operation["step"]) == (
        "waiting",
        "confirming_release",
    )
    lost.h.provider.inspect.return_value = observed(state="terminated")
    await lost.look_for(1)
    assert lost.h.operation["state"] == "succeeded"


@pytest.mark.asyncio
async def test_a_ready_server_whose_delete_keeps_failing_alerts_once(monkeypatch):
    lost = _LostDelete(monkeypatch, state="ready")

    await lost.look_for(120)

    # The second at once, then one every five minutes.
    assert lost.sent[1][0] == timedelta(seconds=30)
    waits = [b[0] - a[0] for a, b in zip(lost.sent[1:], lost.sent[2:], strict=False)]
    assert waits and all(wait >= timedelta(minutes=5) for wait in waits)
    ((_, reason),) = lost.alerts
    assert f"({REF.external_id})" in reason


@pytest.mark.asyncio
async def test_a_retry_after_a_refused_first_delete_counts_from_its_own_request(monkeypatch):
    lost = _LostDelete(monkeypatch, state="ready")
    lost.answer(ProviderError("request_rejected", "Not allowed"))
    await lost.look_for(1)
    assert lost.h.operation["state"] == "blocked"
    lost.alerts.clear()

    lost.now += timedelta(hours=3)
    lost.h.operation["state"] = "running"
    lost.h.provider.inspect.return_value = observed(state="pending")
    lost.answer(ProviderError("result_unknown", "Response lost"))
    await lost.look_for(29)
    assert not lost.alerts
    await lost.look_for(5)
    assert len(lost.alerts) == 1


@pytest.mark.asyncio
async def test_a_retry_for_a_server_never_seen_counts_from_its_own_request(monkeypatch):
    """Its DELETE goes out by the identity that only the acquisition recorded."""
    lost = _LostDelete(monkeypatch, state="failed")
    h = lost.h
    h.allocation.update(external_id=None, nodes=[], hosts=[], observed_state="unknown")
    h.repository.list_operations.return_value = [
        {"kind": "acquire", "result": {"resource_ref": REF.model_dump(mode="json")}}
    ]
    lost.answer(ProviderError("credential_invalid", "Not allowed"))
    await lost.look_for(1)
    assert h.operation["state"] == "blocked"
    assert [ref for _, ref in lost.sent] == [REF]
    lost.alerts.clear()

    lost.now += timedelta(hours=3)
    h.operation["state"] = "running"
    lost.answer(ProviderError("result_unknown", "Response lost"))
    await lost.look_for(29)
    assert not lost.alerts
    await lost.look_for(5)
    assert len(lost.alerts) == 1


@pytest.mark.asyncio
async def test_a_release_begun_before_the_update_counts_from_its_commit(monkeypatch):
    lost = _LostDelete(monkeypatch, state="pending")
    lost.h.operation["result"].update(release_requested=True, external_pending=True)

    await lost.look_for(29)
    assert not lost.alerts
    await lost.look_for(5)

    assert len(lost.alerts) == 1
    assert not lost.sent
