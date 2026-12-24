"""When a server's renewal is asked for again, and when one that waited is not sent."""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import pairwise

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
        "created_at": NOW - timedelta(minutes=minutes_ago),
        "updated_at": NOW - timedelta(minutes=minutes_ago),
        "result": {"blocked_reasons": [{"code": "request_rejected"}]},
    }


@pytest.mark.parametrize(
    ("asked", "nth"),
    [
        ([], 1),
        ([_asked(FIRST, "waiting", 60)], None),
        ([_asked(FIRST, "succeeded", 60)], None),
        ([_asked(FIRST, "blocked", 4)], None),
        ([_asked(FIRST, "blocked", 5)], 2),
        ([_asked(f"{FIRST}:2", "blocked", 9), _asked(FIRST, "blocked", 60)], None),
        ([_asked(f"{FIRST}:2", "blocked", 10), _asked(FIRST, "blocked", 60)], 3),
        # An administrator retried the first one.
        ([_asked(f"{FIRST}:2", "blocked", 60), _asked(FIRST, "pending", 0)], None),
        # Saved settings, or another lease end, start again.
        ([_asked(FIRST.removesuffix("3") + "2", "blocked", 1)], 1),
        ([_asked("renew:allocation-a:1:3", "blocked", 1)], 1),
        # Revision 30 is no repetition of revision 3.
        ([_asked(FIRST + "0", "blocked", 1)], 1),
    ],
)
def test_a_refused_renewal_is_asked_for_again_after_a_growing_wait(asked, nth):
    """``nth`` is the request asked for, and no request id: test names must not hold the time."""
    expected = {None: None, 1: FIRST}.get(nth, f"{FIRST}:{nth}")
    assert next_request(ROW, asked, NOW, END) == expected


def test_the_wait_ends_at_an_hour():
    asked = [_asked(FIRST, "blocked", 600)]
    asked += [_asked(f"{FIRST}:{n}", "blocked", 60) for n in range(2, 12)]
    assert next_request(ROW, asked, NOW, END) == f"{FIRST}:12"
    asked[-1]["updated_at"] = NOW - timedelta(minutes=59)
    assert next_request(ROW, asked, NOW, END) is None


@pytest.mark.parametrize("window", [130, 60, 7])
def test_a_refused_renewal_is_asked_for_until_shortly_before_the_end(window):
    """Counted back from the end, in minutes; the longest wait alone would leave the last hour."""
    asked, left = [], []
    for minute in range(window * 2):
        now = END - timedelta(minutes=window - minute)
        request_id = next_request(ROW, asked, now, END)
        if request_id is not None:
            left.append(window - minute)
            asked.append({**_asked(request_id, "blocked", 0), "updated_at": now})
    assert 0 < left[-1] <= 5
    # A provider that answers again in the last half hour is asked in time.
    assert len([minutes for minutes in left if minutes <= 30]) >= (3 if window > 30 else 2)
    assert all(earlier - later >= 5 for earlier, later in pairwise(left))
    assert len(left) <= 12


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


@pytest.fixture
def scheduled(monkeypatch):
    """A server due for renewal, whose stored renewals a test sets; and the alerts sent."""
    sent = []

    async def deliver(event, details):
        assert event == "compute_operation_failing"
        sent.append(details["reason"])

    monkeypatch.setattr("cloud_agent.application.compute_steps.deliver_event", deliver)
    h = harness(monkeypatch, identified=True)
    h.allocation.update(revision=3, expires_at=END, policy=POLICY.model_dump())

    async def schedule(*asked) -> None:
        h.repository.scheduling_inventory.side_effect = None
        h.repository.scheduling_inventory.return_value = ComputeSchedulingSnapshot(
            [h.allocation], {}, {"allocation-a": list(asked)}
        )
        await h.reconciler.schedule()

    h.schedule, h.sent = schedule, sent
    return h


@pytest.mark.parametrize("account", ["verified", "rejected"])
@pytest.mark.asyncio
async def test_the_first_refusal_alerts_once(scheduled, account):
    scheduled.allocation["connection_status"] = account
    for _ in range(3):
        await scheduled.schedule(_asked(FIRST, "blocked", 1))
    assert scheduled.sent == ["extend stopped: request_rejected"]
    scheduled.commands.extend.assert_not_awaited()
    await scheduled.schedule(_asked(FIRST, "blocked", 5))
    assert scheduled.commands.extend.await_count == (1 if account == "verified" else 0)
    await scheduled.schedule(_asked(f"{FIRST}:2", "blocked", 1), _asked(FIRST, "blocked", 6))
    assert len(scheduled.sent) == 1


@pytest.mark.parametrize("state", ["pending", "running", "waiting"])
@pytest.mark.asyncio
async def test_a_renewal_without_an_answer_alerts_after_a_quarter_of_an_hour(scheduled, state):
    """A provider that is busy or down until the end never refuses it."""
    await scheduled.schedule(_asked(FIRST, state, 14))
    assert scheduled.sent == []
    for minutes in (15, 16, 60):
        await scheduled.schedule(_asked(FIRST, state, minutes))
    # Its later refusal is the same trouble.
    await scheduled.schedule(_asked(FIRST, "blocked", 1))
    assert scheduled.sent == ["extend waits: request_rejected"]


@pytest.mark.asyncio
async def test_a_changed_revision_does_not_hide_the_refusal(scheduled):
    """The settings were saved while the first renewal waited, so there are two at once."""
    later = f"{FIRST.removesuffix('3')}4"
    scheduled.allocation["revision"] = 4
    await scheduled.schedule(_asked(FIRST, "waiting", 2))
    scheduled.commands.extend.assert_awaited_once()
    await scheduled.schedule(_asked(later, "pending", 1), _asked(FIRST, "waiting", 3))
    assert scheduled.sent == []
    await scheduled.schedule(_asked(later, "pending", 1), _asked(FIRST, "blocked", 0))
    await scheduled.schedule(_asked(later, "blocked", 0), _asked(FIRST, "blocked", 1))
    assert scheduled.sent == ["extend stopped: request_rejected"]


@pytest.mark.asyncio
async def test_two_refusals_seen_together_alert_once(scheduled):
    later = f"{FIRST.removesuffix('3')}4"
    for minutes in (1, 2):
        await scheduled.schedule(
            _asked(later, "blocked", minutes), _asked(FIRST, "blocked", minutes + 1)
        )
    assert scheduled.sent == ["extend stopped: request_rejected"]


@pytest.mark.asyncio
async def test_a_restarted_control_plane_does_not_report_old_refusals_again(scheduled):
    await scheduled.schedule(_asked(f"{FIRST}:2", "blocked", 1), _asked(FIRST, "blocked", 40))
    assert scheduled.sent == []
