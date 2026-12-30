"""When a server's renewal is asked for again, and when one that waited is not sent."""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import pairwise
from unittest.mock import AsyncMock

import pytest
from tests.unit.test_compute_reconcile import NOW, REF, harness, observed

from cloud_agent.application.compute import compute_extension, compute_steps
from cloud_agent.application.compute.compute_clock import moment
from cloud_agent.application.compute.compute_renewal import (
    next_request,
    not_needed,
    retry_before_end,
)
from cloud_agent.domain.compute_scheduling import ComputeSchedulingSnapshot
from cloud_agent.domain.compute_values import RenewalPolicy
from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt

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

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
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


@pytest.fixture
def accounts(scheduled, monkeypatch):
    """The accounts whose need of a token was not reported yet, by id, with a webhook saved."""
    names = {"lab": "Main", "spare": "Spare"}
    address = "https://portal.example.org"

    async def to_report(ids):
        return [
            {"id": one, "name": names[one], "address": address}
            for one in sorted(ids)
            if one in names
        ]

    async def reported(*, connection_id, address):
        assert address == "https://portal.example.org"
        del names[connection_id]

    monkeypatch.setenv("AGENT_ALERT_WEBHOOK_URL", "https://hooks.example.test/alert")
    scheduled.repository.accounts_to_report.side_effect = to_report
    scheduled.repository.account_reported.side_effect = reported
    scheduled.allocation.update(connection_id="lab", connection_status="needs_token")
    return scheduled


@pytest.mark.asyncio
async def test_an_account_that_needs_its_token_alerts_at_once_and_not_only_before_the_end(accounts):
    accounts.allocation["expires_at"] = NOW + timedelta(days=20)
    for _ in range(3):
        await accounts.schedule()
    [reason] = accounts.sent
    assert "the account Main needs its token again" in reason
    assert "Settings, Servers, Cloud accounts" in reason
    ends = f"{NOW + timedelta(days=20):%Y-%m-%d %H:%M} UTC"
    assert f"The lease ends at {ends}" in reason
    assert "everything that is only on it will be gone then" in reason
    accounts.commands.extend.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_alert_about_an_account_that_was_not_delivered_is_sent_again(
    accounts, monkeypatch
):
    delivered = compute_steps.deliver_event
    failing = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(compute_steps, "deliver_event", failing)
    for _ in range(2):
        await accounts.schedule()
    assert failing.await_count == 2
    monkeypatch.setattr(compute_steps, "deliver_event", delivered)
    for _ in range(3):
        await accounts.schedule()
    assert len(accounts.sent) == 1


@pytest.mark.asyncio
async def test_an_account_is_reported_once_a_webhook_is_saved(accounts, monkeypatch, caplog):
    monkeypatch.delenv("AGENT_ALERT_WEBHOOK_URL")
    for _ in range(3):
        await accounts.schedule()
    accounts.repository.account_reported.assert_not_awaited()
    # The log says it, and not at every pass.
    assert [record.message for record in caplog.records].count("compute_operation_failing") == 1
    accounts.sent.clear()
    monkeypatch.setenv("AGENT_ALERT_WEBHOOK_URL", "https://hooks.example.test/alert")
    for _ in range(3):
        await accounts.schedule()
    assert len(accounts.sent) == 1


@pytest.mark.asyncio
async def test_one_alert_for_an_account_names_every_server_whose_lease_it_holds(accounts):
    def server(name, account="lab", **over):
        own = {"id": name, "name": name, "hosts": [], "connection_id": account}
        return {**accounts.allocation, **own, **over}

    rows = [
        server("later", expires_at=END + timedelta(days=9)),
        server("first"),
        server("other", "spare"),
        # Nothing would be asked for these.
        server("by-hand", policy={**POLICY.model_dump(), "enabled": False}),
        server("observed", management_mode="observe"),
        server("leaving", release_committed_at=NOW),
        server("ended", expires_at=NOW - timedelta(minutes=1)),
        server("no-end", expires_at=None),
        server("fine", connection_status="verified"),
    ]
    await accounts.reconciler.renewal.report_accounts(rows, NOW)
    main, spare = accounts.sent
    assert main.endswith("Not renewed either: later")
    assert "Not renewed either" not in spare
    [call] = accounts.repository.accounts_to_report.await_args_list
    assert set(call.args[0]) == {"lab", "spare"}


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


def _renew_before(scheduled, seconds: int) -> None:
    scheduled.allocation["policy"].update(
        renew_before_seconds=seconds,
        stop_new_groups_before_seconds=60,
        stop_claims_before_seconds=60,
        move_out_before_seconds=0,
    )


def _ending(scheduled, minutes: float, *asked: tuple[str, float]):
    """Bring the end that near; what was asked for it, and how long ago."""
    end = NOW + timedelta(minutes=minutes)
    first = f"renew:allocation-a:{int(end.timestamp())}:3"
    scheduled.allocation["expires_at"] = end
    return scheduled.schedule(*[_asked(first, state, ago) for state, ago in asked])


@pytest.mark.parametrize("state", ["blocked", "waiting"])
@pytest.mark.asyncio
async def test_a_lease_about_to_end_is_reported_once_more(scheduled, state):
    await _ending(scheduled, 31, (state, 20))
    [first] = scheduled.sent
    for _ in range(3):
        await _ending(scheduled, 29, (state, 22))
    _, last = scheduled.sent
    end = NOW + timedelta(minutes=29)
    assert first in {"extend stopped: request_rejected", "extend waits: request_rejected"}
    assert last == (
        f"extend has not succeeded: request_rejected. The lease ends at {end:%Y-%m-%d %H:%M} UTC. "
        "Unless it is extended first, the server and everything that is only on it will be gone "
        "then"
    )


@pytest.mark.parametrize("state", ["blocked", "waiting"])
@pytest.mark.asyncio
async def test_a_first_trouble_close_to_the_end_is_reported_once(scheduled, state):
    for ago in (15, 16):
        await _ending(scheduled, 14, (state, ago))
    [reason] = scheduled.sent
    assert reason.startswith("extend has not succeeded: request_rejected. The lease ends at ")


@pytest.mark.parametrize("state", ["blocked", "waiting"])
@pytest.mark.parametrize("minutes", [60, 14])
@pytest.mark.asyncio
async def test_trouble_is_reported_although_the_last_read_named_no_end(scheduled, state, minutes):
    scheduled.allocation["expiration_known"] = False
    for _ in range(2):
        await _ending(scheduled, minutes, (state, 20))
    assert len(scheduled.sent) == 1
    scheduled.commands.extend.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_renewal_asked_for_after_the_end_gets_time_for_its_answer(scheduled):
    await _ending(scheduled, -3, ("pending", 0.5))
    assert scheduled.sent == []
    await _ending(scheduled, -4, ("waiting", 1.5))
    assert scheduled.sent == ["extend waits: request_rejected"]


@pytest.mark.asyncio
async def test_a_server_replaced_in_time_is_not_said_to_be_lost(scheduled, monkeypatch):
    rotation = scheduled.reconciler.rotation
    monkeypatch.setattr(rotation, "due", lambda *_args: None)
    monkeypatch.setattr(rotation, "remind", AsyncMock())
    monkeypatch.setattr(rotation, "replaces_renewal", lambda *_args: True)
    monkeypatch.setattr(rotation, "replaces_in_time", AsyncMock(return_value=True))
    await _ending(scheduled, 20, ("blocked", 1))
    assert scheduled.sent == ["extend stopped: request_rejected"]


@pytest.mark.parametrize(
    ("minutes", "asked", "window"),
    [
        # Half of a short window is sooner than 30 minutes.
        (6, ("blocked", 1), 600),
        # Just asked for: it may be granted at once.
        (20, ("pending", 1), 7200),
        (20, None, 7200),
        (0, ("blocked", 1), 7200),
    ],
)
@pytest.mark.asyncio
async def test_no_second_report_without_need(scheduled, minutes, asked, window):
    _renew_before(scheduled, window)
    await _ending(scheduled, minutes, *([asked] if asked else []))
    assert not [reason for reason in scheduled.sent if "The lease ends" in reason]


@pytest.mark.asyncio
async def test_a_rejected_account_is_reported_before_the_end_although_nothing_is_asked(scheduled):
    scheduled.allocation["connection_status"] = "rejected"
    await _ending(scheduled, 40)
    assert scheduled.sent == []
    for _ in range(2):
        await _ending(scheduled, 20)
    [reason] = scheduled.sent
    assert reason.startswith(
        "extend has not succeeded: the provider refuses the credential of this server's account. "
        "The lease ends at "
    )
    scheduled.commands.extend.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_short_window_reports_an_open_renewal_before_its_end(scheduled):
    """Ten minutes in all, so an answer is not waited for a quarter of an hour."""
    _renew_before(scheduled, 600)
    await _ending(scheduled, 6, ("waiting", 3))
    assert scheduled.sent == []
    await _ending(scheduled, 6, ("waiting", 6))
    assert scheduled.sent == ["extend waits: request_rejected"]


@pytest.mark.parametrize(
    ("minutes", "expected"), [(None, 600), (60, 600), (10, 300), (1, 30), (0.5, 30), (-1, 600)]
)
def test_an_open_renewal_is_tried_sooner_near_the_end(minutes, expected):
    end = None if minutes is None else NOW + timedelta(minutes=minutes)
    assert retry_before_end(600, {"expires_at": end}, NOW) == expected
    assert retry_before_end(30, {"expires_at": end}, NOW) == 30


@pytest.mark.parametrize(
    ("kind", "code", "expected"),
    [
        ("extend", "invalid_response", 120),
        ("inspect", "invalid_response", 120),
        ("extend", "capacity_unavailable", 120),
        ("inspect", "capacity_unavailable", 300),
    ],
)
@pytest.mark.asyncio
async def test_a_failed_try_near_the_end_is_followed_by_an_early_one(
    monkeypatch, kind, code, expected
):
    h = harness(monkeypatch, kind=kind, identified=True)
    end = NOW + timedelta(minutes=4)
    if kind == "extend":
        h.operation.update(_operation())
    h.operation["result"] = {
        "retry_streak": {"code": code, "step": h.operation["step"], "count": 9}
    }
    h.allocation.update(expires_at=end, policy=POLICY.model_dump())
    h.provider.inspect.side_effect = ProviderError(code, "?", retryable=True)
    await h.reconciler.execute(h.operation)
    assert h.operation["state"] == "waiting"
    finish = h.repository.finish_operation.await_args.kwargs
    assert finish["retry_after_seconds"] == pytest.approx(expected, abs=1)


@pytest.fixture
def lost(monkeypatch):
    """A renewal asked for eight minutes before the end, whose answers are lost."""
    h = harness(monkeypatch, kind="extend", identified=True)
    end = NOW + timedelta(minutes=8)
    request_id = f"renew:allocation-a:{int(end.timestamp())}:3"
    h.operation.update(_operation(request_id=request_id))
    h.allocation.update(expires_at=end, policy=POLICY.model_dump())
    h.provider.inspect.return_value = observed(expires=end)
    h.provider.extend.return_value = ProviderReceipt(outcome="unknown", resource=REF)

    async def run(minutes: float) -> None:
        monkeypatch.setattr(compute_extension, "_now", lambda: NOW + timedelta(minutes=minutes))
        h.operation["state"] = "running"
        await h.reconciler.execute(h.operation)

    h.run = run
    return h


@pytest.mark.asyncio
async def test_a_lost_renewal_close_to_the_end_is_sent_again_for_the_same_end(lost):
    """The provider never got the first request."""
    target = lost.operation["parameters"]["target_expires_at"]
    await lost.run(0)
    await lost.run(3)
    assert lost.operation["state"] == "waiting"
    lost.provider.extend.assert_awaited_once()
    lost.provider.extend.return_value = ProviderReceipt(
        outcome="confirmed", resource=REF, observation=observed(expires=moment(target))
    )
    await lost.run(4)
    assert (lost.operation["state"], lost.operation["step"]) == ("succeeded", "extended")
    sent = [call.args[1].target_expires_at for call in lost.provider.extend.await_args_list]
    assert sent == [moment(target)] * 2


@pytest.mark.asyncio
async def test_a_lost_renewal_that_was_applied_is_not_sent_again(lost):
    await lost.run(0)
    target = moment(lost.operation["parameters"]["target_expires_at"])
    lost.provider.inspect.return_value = observed(expires=target)
    await lost.run(4)
    assert (lost.operation["state"], lost.operation["step"]) == ("succeeded", "extended")
    lost.provider.extend.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_lost_renewal_that_was_applied_in_part_is_not_sent_again(lost):
    await lost.run(0)
    lost.provider.inspect.return_value = observed(expires=NOW + timedelta(minutes=30))
    await lost.run(4)
    assert (lost.operation["state"], lost.operation["step"]) == ("blocked", "partial_extension")
    lost.provider.extend.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_lost_renewal_is_sent_again_only_while_the_policy_wants_it(lost):
    await lost.run(0)
    lost.allocation["policy"]["enabled"] = False
    await lost.run(4)
    assert (lost.operation["state"], lost.operation["step"]) == ("succeeded", "not_needed")
    assert lost.operation["result"]["external_pending"] is False
    lost.provider.extend.assert_awaited_once()


@pytest.mark.asyncio
async def test_lost_renewals_end_with_the_lease(lost):
    """Each waits half the time left, and at least 30 seconds."""
    for half_minutes in range(24):
        await lost.run(half_minutes / 2)
    # At 0, 4, 6, 7 and 7.5 minutes.
    assert lost.provider.extend.await_count == 5
    await lost.run(18)
    assert (lost.operation["state"], lost.operation["step"]) == ("blocked", "extension_unconfirmed")
    assert lost.provider.extend.await_count == 5
