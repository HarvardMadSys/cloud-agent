"""When a server's renewal is asked for again, and when one that waited is not sent."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from tests.unit.test_compute_reconcile import NOW, harness, observed

from cloud_agent.application.compute_renewal import next_request, not_needed
from cloud_agent.ports.compute_resources import ComputeSchedulingSnapshot
from cloud_agent.schemas.compute import RenewalPolicy

END = NOW + timedelta(hours=2)
FIRST = f"renew:allocation-a:{int(END.timestamp())}:3"
ROW = {"id": "allocation-a", "revision": 3}
POLICY = RenewalPolicy(
    enabled=True, reason="keep", renew_before_seconds=7200, extend_to_horizon_seconds=28800
)


def _asked(request_id: str, state: str, minutes_ago: float) -> dict:
    return {
        "id": request_id,
        "kind": "extend",
        "request_id": request_id,
        "state": state,
        "step": "pending",
        "updated_at": NOW - timedelta(minutes=minutes_ago),
        "result": {"blocked_reasons": [{"code": "request_rejected"}]},
    }


@pytest.mark.parametrize(
    ("asked", "expected"),
    [
        ([], FIRST),
        ([_asked(FIRST, "waiting", 60)], None),
        ([_asked(FIRST, "succeeded", 60)], None),
        ([_asked(FIRST, "blocked", 4)], None),
        ([_asked(FIRST, "blocked", 5)], f"{FIRST}:2"),
        ([_asked(f"{FIRST}:2", "blocked", 9), _asked(FIRST, "blocked", 60)], None),
        ([_asked(f"{FIRST}:2", "blocked", 10), _asked(FIRST, "blocked", 60)], f"{FIRST}:3"),
        # An administrator retried the first one.
        ([_asked(f"{FIRST}:2", "blocked", 60), _asked(FIRST, "pending", 0)], None),
        # Saved settings, or another lease end, start again.
        ([_asked(FIRST.removesuffix("3") + "2", "blocked", 1)], FIRST),
        ([_asked("renew:allocation-a:1:3", "blocked", 1)], FIRST),
        # Revision 30 is no repetition of revision 3.
        ([_asked(FIRST + "0", "blocked", 1)], FIRST),
    ],
)
def test_a_refused_renewal_is_asked_for_again_after_a_growing_wait(asked, expected):
    assert next_request(ROW, asked, NOW, END) == expected


def test_the_wait_ends_at_an_hour():
    asked = [_asked(FIRST, "blocked", 600)]
    asked += [_asked(f"{FIRST}:{n}", "blocked", 60) for n in range(2, 12)]
    assert next_request(ROW, asked, NOW, END) == f"{FIRST}:12"
    asked[-1]["updated_at"] = NOW - timedelta(minutes=59)
    assert next_request(ROW, asked, NOW, END) is None


def _operation(target: datetime = NOW + timedelta(hours=8), **change) -> dict:
    parameters = {"target_expires_at": target.isoformat(), "reason": "keep"}
    return {
        "request_id": f"{FIRST}:2",
        "requested_by": "compute-renewal",
        "parameters": parameters,
        **change,
    }


@pytest.mark.parametrize(
    ("operation", "policy", "end", "sent"),
    [
        (_operation(), {}, END, True),
        # An earlier request took effect after its answer was lost.
        (_operation(), {}, END + timedelta(hours=3), False),
        (_operation(), {"enabled": False}, END, False),
        (_operation(), {"extend_to_horizon_seconds": 14400}, END, False),
        # An administrator asked for this one, and the policy does not limit it.
        (
            _operation(requested_by="admin:a", request_id="extend"),
            {"enabled": False},
            END + timedelta(hours=3),
            True,
        ),
        (_operation(), {}, None, True),
    ],
)
def test_a_renewal_that_waited_is_sent_only_while_the_policy_wants_it(operation, policy, end, sent):
    allocation = {"id": "allocation-a", "policy": {**POLICY.model_dump(), **policy}}
    assert (not_needed(operation, allocation, end, NOW) is None) is sent


@pytest.mark.asyncio
async def test_a_renewal_the_policy_no_longer_allows_reaches_no_provider(monkeypatch):
    h = harness(monkeypatch, kind="extend", identified=True)
    h.operation.update(_operation())
    h.allocation["policy"] = {**POLICY.model_dump(), "enabled": False}
    h.provider.inspect.return_value = observed(expires=END)
    await h.reconciler.execute(h.operation)
    assert (h.operation["state"], h.operation["step"]) == ("succeeded", "not_needed")
    h.provider.extend.assert_not_awaited()


@pytest.mark.parametrize("account", ["verified", "rejected"])
@pytest.mark.asyncio
async def test_the_first_refusal_alerts_once(monkeypatch, account):
    sent = []

    async def deliver(event, details):
        sent.append((event, details["reason"]))

    monkeypatch.setattr("cloud_agent.application.compute_steps.deliver_event", deliver)
    h = harness(monkeypatch, identified=True)
    h.allocation.update(
        revision=3, expires_at=END, policy=POLICY.model_dump(), connection_status=account
    )
    asked = [_asked(FIRST, "blocked", 1)]

    async def passes(times: int) -> None:
        h.repository.scheduling_inventory.side_effect = None
        h.repository.scheduling_inventory.return_value = ComputeSchedulingSnapshot(
            [h.allocation], {}, {"allocation-a": asked}
        )
        for _ in range(times):
            await h.reconciler.schedule()

    await passes(3)
    assert sent == [("compute_operation_failing", "extend stopped: request_rejected")]
    h.commands.extend.assert_not_awaited()
    asked[0]["updated_at"] = NOW - timedelta(minutes=5)
    await passes(1)
    assert h.commands.extend.await_count == (1 if account == "verified" else 0)
    asked.insert(0, _asked(f"{FIRST}:2", "blocked", 1))
    await passes(1)
    assert len(sent) == 1
