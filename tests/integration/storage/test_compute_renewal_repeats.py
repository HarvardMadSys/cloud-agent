"""One odd answer of the provider does not end a server's renewal."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_workflow import rig, run_next

from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt
from cloud_agent.schemas.compute import ExtendComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

HORIZON = timedelta(hours=8)
_POLICY = (
    '{"enabled":true,"reason":"keep","renew_before_seconds":7200,"extend_to_horizon_seconds":28800}'
)


@pytest.fixture
def alerts(monkeypatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def deliver(event, details):
        sent.append((event, details["reason"]))

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    return sent


async def _near_its_end(r, db) -> str:
    """A ready server due for renewal, at a provider that grants what it is asked for."""
    assert (await run_next(r))["state"] == "succeeded"
    allocation_id = r.op["allocation_id"]
    end = (datetime.now(UTC) + timedelta(hours=2)).replace(microsecond=0)
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET expires_at=$3,policy=$2::jsonb WHERE id=$1",
            allocation_id,
            _POLICY,
            end,
        )
    healthy = r.observation.model_copy(update={"expires_at": end})

    async def extend(_ref, request):
        extended = healthy.model_copy(update={"expires_at": request.target_expires_at})
        r.provider.inspect.return_value = extended
        return ProviderReceipt(outcome="confirmed", resource=healthy.ref, observation=extended)

    r.provider.inspect.return_value = healthy
    r.provider.extend = AsyncMock(side_effect=extend)
    return allocation_id


async def _later(db, minutes: int) -> None:
    """Let the operations' clocks run on without the lease coming closer."""
    async with db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations SET next_attempt_at=NOW(),
               updated_at=updated_at-make_interval(mins=>$1),
               result=CASE WHEN result ? 'extension_requested_at' THEN jsonb_set(
                   result,'{extension_requested_at}',to_jsonb(
                       ((result->>'extension_requested_at')::timestamptz
                        -make_interval(mins=>$1))::text)) ELSE result END""",
            minutes,
        )


async def _pass(r) -> None:
    await r.worker.reconciler.schedule()
    claimed = await r.repo.claim_operation(worker_id="workflow")
    if claimed is not None:
        await r.worker.execute_claimed(claimed)


async def _renewals(r) -> list[str]:
    operations = await r.repo.list_operations(kinds=["extend"])
    return [op["state"] for op in reversed(operations)]


@pytest.mark.parametrize(
    "code",
    ["invalid_response", "resource_visibility_unknown", "request_rejected", "credential_invalid"],
)
async def test_a_refused_renewal_is_asked_for_again(
    code, host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    allocation_id = await _near_its_end(r, host_pool_db)
    r.provider.inspect.side_effect = [ProviderError(code, "odd answer")]
    await _pass(r)
    assert await _renewals(r) == ["blocked"]

    r.provider.inspect.side_effect = None
    await _pass(r)
    await _pass(r)
    assert await _renewals(r) == ["blocked"], "not at once"
    await _later(host_pool_db, 6)
    before = datetime.now(UTC)
    await _pass(r)
    await _pass(r)

    assert await _renewals(r) == ["blocked", "succeeded"]
    r.provider.extend.assert_awaited_once()
    end = (await r.repo.get_allocation(allocation_id))["expires_at"]
    # Never more than the policy's horizon from the moment it asked.
    assert before + HORIZON - timedelta(seconds=1) <= end <= datetime.now(UTC) + HORIZON
    assert alerts == [("compute_operation_failing", f"extend stopped: {code}")]


async def test_a_renewal_the_provider_applied_late_is_not_followed_by_another(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    allocation_id = await _near_its_end(r, host_pool_db)
    grant = r.provider.extend.side_effect
    asked = []

    async def unanswered(ref, request):
        asked.append(request)
        return ProviderReceipt(outcome="unknown", resource=ref)

    r.provider.extend.side_effect = unanswered
    await _pass(r)
    await _later(host_pool_db, 11)
    await _pass(r)
    assert await _renewals(r) == ["blocked"]
    await _later(host_pool_db, 6)
    await r.worker.reconciler.schedule()
    assert await _renewals(r) == ["blocked", "pending"]
    # The first request takes effect between the two.
    await grant(r.observation.ref, asked[0])
    await run_next(r)

    assert await _renewals(r) == ["blocked", "succeeded"]
    assert len(asked) == 1
    end = (await r.repo.get_allocation(allocation_id))["expires_at"]
    assert end == asked[0].target_expires_at
    assert alerts == [("compute_operation_failing", "extend stopped: extension_unconfirmed")]


async def test_a_server_whose_release_is_committed_is_not_extended(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    """Neither by a new request nor by one that was queued before the commit."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    allocation_id = await _near_its_end(r, host_pool_db)
    r.provider.inspect.side_effect = [ProviderError("request_rejected", "odd answer")]
    await _pass(r)
    r.provider.inspect.side_effect = None
    await _later(host_pool_db, 6)
    await r.worker.reconciler.schedule()
    assert await _renewals(r) == ["blocked", "pending"]
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET desired_state='absent',"
            "release_committed_at=NOW() WHERE id=$1",
            allocation_id,
        )
    for _ in range(3):
        await _later(host_pool_db, 90)
        await _pass(r)
    assert await _renewals(r) == ["blocked", "pending"]
    r.provider.extend.assert_not_awaited()


@pytest.mark.parametrize("replacement", [False, True])
async def test_a_provider_that_is_busy_until_the_end_is_reported(
    replacement, host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    """Such a renewal stays open. A server with replacement moves meanwhile."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    allocation_id = await _near_its_end(r, host_pool_db)
    grant = r.provider.extend.side_effect
    if replacement:
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                """UPDATE agent_compute_allocations
                   SET policy=policy||'{"rotation_enabled":true,"node_types":["r6615"]}'"""
            )
    r.provider.extend.side_effect = ProviderError("rate_limited", "Slow down", retryable=True)
    await _pass(r)
    assert await _renewals(r) == ["waiting"]
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET created_at=created_at-INTERVAL '16 minutes'"
        )
    for _ in range(3):
        await _pass(r)
    assert alerts == [("compute_operation_failing", "extend waits: rate_limited")]
    assert await r.repo.list_operations(kinds=["rotate"]) == []

    # Half of the lead time is left: the end moves, and with it the renewal that waits for it.
    end = (datetime.now(UTC) + timedelta(minutes=50)).replace(microsecond=0)
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_compute_allocations SET expires_at=$1", end)
        await conn.execute(
            "UPDATE agent_compute_operations SET request_id=$1 WHERE kind='extend'",
            f"renew:{allocation_id}:{int(end.timestamp())}:0",
        )
    r.provider.inspect.return_value = r.provider.inspect.return_value.model_copy(
        update={"expires_at": end}
    )
    await r.worker.reconciler.schedule()
    moves = await r.repo.list_operations(kinds=["rotate"])
    assert len(moves) == (1 if replacement else 0)
    if replacement:
        assert moves[0]["parameters"]["trigger"] == "renewal_unconfirmed"
        # The open renewal does not hold it back.
        assert (await r.repo.claim_operation(worker_id="workflow"))["kind"] == "rotate"
        return

    # The provider answers again shortly before the end, and the open renewal goes through.
    r.provider.extend.side_effect = grant
    await _later(host_pool_db, 0)
    for _ in range(3):
        await _pass(r)
    assert "succeeded" in await _renewals(r)
    assert (await r.repo.get_allocation(allocation_id))["expires_at"] > end + timedelta(hours=6)


async def test_an_extension_asked_for_before_the_providers_window_waits_for_it(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    """Chameleon extends a lease only near its end. Asked earlier, it is asked again until then."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    allocation_id = await _near_its_end(r, host_pool_db)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET policy='{}' WHERE id=$1", allocation_id
        )
    grants = r.provider.extend.side_effect
    r.provider.extend.side_effect = ProviderError(
        "invalid_configuration", "Only in its last 48 hours.", retryable=True
    )
    target = (datetime.now(UTC) + timedelta(days=7)).replace(microsecond=0)
    await r.commands.extend(
        allocation_id,
        ExtendComputeRequest(request_id="by-hand", target_expires_at=target, reason="course"),
        actor="admin",
    )
    await _pass(r)
    assert await _renewals(r) == ["waiting"]

    # Meanwhile it holds back no other operation of its server.
    await r.repo.create_operation(
        request_id="look",
        fingerprint="look",
        kind="inspect",
        allocation_id=allocation_id,
        parameters={},
        requested_by=None,
    )
    looked = await run_next(r)
    assert (looked["kind"], looked["state"]) == ("inspect", "succeeded")

    r.provider.extend.side_effect = grants
    await _later(host_pool_db, 10)
    await _pass(r)
    assert await _renewals(r) == ["succeeded"]
    assert (await r.repo.get_allocation(allocation_id))["expires_at"] == target
