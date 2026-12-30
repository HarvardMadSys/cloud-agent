"""A lost deletion of a broken server is requested again, although it lists no whole node list."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from tests.support.compute_workflow import rig, run_next

from cloud_agent.application.compute import compute_release
from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt
from cloud_agent.schemas.compute import RetireComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _release_with_a_lost_answer(host_pool_store, hosts, monkeypatch, **shown):
    """A committed release whose DELETE got no answer; the provider then shows ``shown``."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    row = await r.repo.get_allocation(r.op["allocation_id"])
    await r.commands.retire(
        row["id"],
        RetireComputeRequest(request_id="release", expected_revision=row["revision"]),
        actor="admin",
    )

    async def release(ref, _intent):
        now = datetime.now(UTC)
        r.provider.inspect.side_effect = None
        r.provider.inspect.return_value = r.observation.model_copy(
            update={
                "observed_at": now,
                "expires_at": now + timedelta(hours=4),
                "scope_complete": False,
                **shown,
            }
        )
        raise ProviderError("result_unknown", "Response lost")

    r.provider.release.side_effect = release
    first = await run_next(r)
    assert (first["state"], first["step"]) == ("waiting", "confirming"), first
    return r


async def _look_again(r, db, monkeypatch, *, minutes: int) -> dict:
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
        )
    monkeypatch.setattr(
        compute_release, "_now", lambda: datetime.now(UTC) + timedelta(minutes=minutes)
    )
    return await run_next(r)


async def _nodes(db) -> list[tuple[str, str]]:
    async with db.acquire() as conn:
        rows = await conn.fetch(
            "SELECT provider_node_id,instance_identity FROM agent_compute_nodes ORDER BY 1"
        )
    return [tuple(row) for row in rows]


@pytest.mark.parametrize("state", ["failed", "unknown"])
@pytest.mark.parametrize("listed", ["all", "one-of-two", "none"])
async def test_a_broken_server_is_deleted_again(
    host_pool_db, host_pool_store, hosts, monkeypatch, state, listed
):
    r = await _release_with_a_lost_answer(
        host_pool_store,
        hosts,
        monkeypatch,
        state=state,
        raw_state=state,
        **({"nodes": ()} if listed == "none" else {}),
    )
    if listed == "one-of-two":
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                """INSERT INTO agent_compute_nodes
                   (id,allocation_id,provider_node_id,instance_identity,name)
                   SELECT 'second',allocation_id,'second','second-instance','second'
                   FROM agent_compute_nodes"""
            )
    nodes = await _nodes(host_pool_db)

    early = await _look_again(r, host_pool_db, monkeypatch, minutes=1)
    assert (early["state"], early["step"]) == ("waiting", "confirming_release"), early
    assert r.provider.release.await_count == 1
    allocation = await r.repo.get_allocation(early["allocation_id"])
    assert (allocation["observed_state"], allocation["scope_complete"]) == (state, False)
    assert await _nodes(host_pool_db) == nodes

    ended = r.observation.model_copy(
        update={"state": "terminated", "raw_state": "delete_acknowledged"}
    )

    async def answered(ref, _intent):
        return ProviderReceipt(outcome="confirmed", resource=ref, observation=ended)

    r.provider.release.side_effect = answered
    done = await _look_again(r, host_pool_db, monkeypatch, minutes=6)

    assert done["state"] == "succeeded", done
    first, second = r.provider.release.await_args_list
    assert first.args[0].external_id == second.args[0].external_id


@pytest.mark.parametrize("foreign", ["renamed", "added"])
async def test_a_foreign_node_still_stops_the_release(
    host_pool_db, host_pool_store, hosts, monkeypatch, foreign
):
    def nodes(own):
        other = own.model_copy(update={"instance_identity": "someone-else"})
        if foreign == "renamed":
            return (other,)
        return (own, other.model_copy(update={"provider_node_id": "another"}))

    r = await _release_with_a_lost_answer(host_pool_store, hosts, monkeypatch, state="failed")
    r.provider.inspect.return_value = r.provider.inspect.return_value.model_copy(
        update={"nodes": nodes(r.observation.nodes[0])}
    )
    known = await _nodes(host_pool_db)

    stopped = await _look_again(r, host_pool_db, monkeypatch, minutes=6)

    assert stopped["state"] == "blocked"
    assert stopped["result"]["blocked_reasons"][0]["code"] == "resource_identity_changed"
    assert r.provider.release.await_count == 1
    assert await _nodes(host_pool_db) == known
