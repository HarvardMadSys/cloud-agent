"""Which operations an administrator may cancel, and what a refusal leaves behind."""

from __future__ import annotations

import pytest
from tests.support.compute_resources import autoscale_acquisition, fence, operation, resource
from tests.support.compute_rotation import rig, run_all

from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _block(repo, op: dict, result: dict | None = None) -> None:
    assert await repo.finish_operation(
        **fence(op), state="blocked", step="blocked", result=result or {}
    )


async def _set_state(pool, operation_id: str, state: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state=$2 WHERE id=$1", operation_id, state
        )


async def _own(pool, allocation_id: str, member_state: str) -> None:
    """Make the server one the autoscaler added."""
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members
               (allocation_id,deployment_profile,state) VALUES ($1,'route',$2)""",
            allocation_id,
            member_state,
        )


async def _retirement_holds(pool, operation_id: str) -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval(
            """SELECT count(*) FROM agent_host_admission_holds
               WHERE purpose='retirement' AND source_id=$1""",
            operation_id,
        )


async def test_an_unknown_operation_is_not_found(host_pool_store):
    with pytest.raises(ValueError, match=r"^operation_not_found$"):
        await host_pool_store.compute_resources.cancel_operation("missing")


@pytest.mark.parametrize(
    ("kind", "result", "refusal"),
    [
        ("retire", {"external_pending": True}, "external_operation_unresolved"),
        ("extend", {"external_pending": True}, "external_operation_unresolved"),
        ("extend", {}, "operation_not_cancellable"),
        # Only an acquisition the autoscaler started can be cancelled.
        ("acquire", {"external_pending": False}, "operation_not_cancellable"),
    ],
)
async def test_a_refused_cancellation_changes_nothing(
    host_pool_store, hosts, kind, result, refusal
):
    repo = host_pool_store.compute_resources
    allocation_id, _node, _ = await resource(host_pool_store, hosts)
    op = await operation(repo, allocation_id, kind)
    await _block(repo, op, result)
    allocation = await repo.get_allocation(allocation_id)
    before = await repo.get_operation(op["id"])

    with pytest.raises(ValueError, match=rf"^{refusal}$"):
        await repo.cancel_operation(op["id"])

    assert await repo.get_operation(op["id"]) == before
    assert await repo.get_allocation(allocation_id) == allocation


async def test_an_acquisition_without_a_server_cannot_be_cancelled(host_pool_store):
    repo = host_pool_store.compute_resources
    op = await operation(repo, None, "acquire")
    await _block(repo, op, {"external_pending": False})

    with pytest.raises(ValueError, match=r"^operation_not_cancellable$"):
        await repo.cancel_operation(op["id"])


@pytest.mark.parametrize("kind", ["acquire", "retire"])
async def test_an_operation_of_a_released_autoscaled_server_cannot_be_cancelled(
    host_pool_db, host_pool_store, hosts, kind
):
    repo = host_pool_store.compute_resources
    allocation_id, _node, _ = await resource(host_pool_store, hosts)
    op = await operation(repo, allocation_id, kind)
    if kind == "retire":
        await repo.begin_retirement(allocation_id=allocation_id, operation_id=op["id"])
    await _block(repo, op, {"external_pending": False})
    await _own(host_pool_db, allocation_id, "released")
    holds = await _retirement_holds(host_pool_db, op["id"])

    with pytest.raises(ValueError, match=r"^operation_not_cancellable$"):
        await repo.cancel_operation(op["id"])

    assert (await repo.get_operation(op["id"]))["state"] == "blocked"
    assert await _retirement_holds(host_pool_db, op["id"]) == holds == (kind == "retire")


async def test_a_cancelled_acquisition_says_the_provider_was_never_asked(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    _allocation_id, op = await autoscale_acquisition(
        host_pool_db, host_pool_store, request_id="says", result={"external_pending": False}
    )

    cancelled = await repo.cancel_operation(op["id"])

    assert cancelled["message"] == "Acquisition cancelled before provider submission."
    assert cancelled["completed_at"] is not None


async def _freed(r, pool, allocation_id: str) -> None:
    """Run what was queued; the provider freed what this server's acquisition set aside."""
    [discard] = await r.repo.list_operations(allocation_id=allocation_id, kinds=["discard"])
    await run_all(r, pool)
    discard = await r.repo.get_operation(discard["id"])
    assert discard["state"] == "succeeded", discard
    assert discard["result"]["release_evidence"] == {"source": "never_created"}
    assert r.cloud.freed == [allocation_id]
    assert r.cloud.released == []
    assert (await r.repo.get_allocation(allocation_id))["observed_state"] == "absent"


async def test_an_acquisition_confirmed_to_have_created_nothing_frees_what_it_set_aside(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """Chameleon may have allocated a public IP before the create it never answered."""
    r = await rig(host_pool_store, hosts, monkeypatch)

    async def unanswered(request, intent):
        return ProviderReceipt(outcome="unknown")

    monkeypatch.setattr(r.cloud, "acquire", unanswered)
    await run_all(r, host_pool_db)
    [acquire] = await r.repo.list_operations(allocation_id=r.allocation_id)
    assert acquire["state"] == "unknown", acquire

    await r.repo.confirm_acquisition_absent(operation_id=acquire["id"])

    await _freed(r, host_pool_db, r.allocation_id)


async def test_a_cancelled_autoscaled_acquisition_frees_what_it_set_aside(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await run_all(r, host_pool_db)
    allocation_id, op = await autoscale_acquisition(
        host_pool_db, host_pool_store, request_id="frees", result={"external_pending": False}
    )

    await r.repo.cancel_operation(op["id"])

    await _freed(r, host_pool_db, allocation_id)


async def test_a_server_stays_until_what_its_acquisition_set_aside_is_freed(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """Its records are the only trace of that; a release that stopped can be retried."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    await run_all(r, host_pool_db)
    allocation_id, op = await autoscale_acquisition(
        host_pool_db, host_pool_store, request_id="kept", result={"external_pending": False}
    )
    await r.repo.cancel_operation(op["id"])

    async def remove() -> None:
        row = await r.repo.get_allocation(allocation_id)
        await r.repo.remove_allocation(
            allocation_id=allocation_id, expected_revision=row["revision"]
        )

    with pytest.raises(ValueError, match=r"^external_operation_unresolved$"):
        await remove()

    release = r.cloud.release_unacquired

    async def unanswered(intent):
        raise ProviderError("result_unknown", "The provider did not answer")

    monkeypatch.setattr(r.cloud, "release_unacquired", unanswered)
    await run_all(r, host_pool_db)
    [discard] = await r.repo.list_operations(allocation_id=allocation_id, kinds=["discard"])
    assert discard["state"] in {"blocked", "unknown"}, discard
    with pytest.raises(ValueError, match=r"^external_operation_unresolved$"):
        await remove()
    assert "retry" in (await r.commands.operation_view(discard))["allowed_actions"]

    monkeypatch.setattr(r.cloud, "release_unacquired", release)
    await r.repo.retry_operation(discard["id"])
    await _freed(r, host_pool_db, allocation_id)
    await remove()
    assert await r.repo.get_allocation(allocation_id) is None


async def test_an_acquisition_whose_server_is_being_retired_stays_as_it_was(
    host_pool_db, host_pool_store
):
    """The route cannot be freed under the retirement, so the whole cancellation rolls back."""
    repo = host_pool_store.compute_resources
    allocation_id, op = await autoscale_acquisition(
        host_pool_db, host_pool_store, request_id="retiring", result={"external_pending": False}
    )
    await operation(repo, allocation_id, "retire")
    allocation = await repo.get_allocation(allocation_id)

    with pytest.raises(ValueError, match=r"^operation_not_cancellable$"):
        await repo.cancel_operation(op["id"])

    assert (await repo.get_operation(op["id"]))["state"] == "blocked"
    assert await repo.get_allocation(allocation_id) == allocation


async def test_a_server_stays_unwanted_while_another_retirement_is_open(
    host_pool_db, host_pool_store, hosts
):
    repo = host_pool_store.compute_resources
    allocation_id, _node, _ = await resource(host_pool_store, hosts)
    first = await operation(repo, allocation_id)
    await repo.begin_retirement(allocation_id=allocation_id, operation_id=first["id"])
    await _set_state(host_pool_db, first["id"], "failed")
    second = await operation(repo, allocation_id)
    await repo.begin_retirement(allocation_id=allocation_id, operation_id=second["id"])
    await _block(repo, second)
    await _set_state(host_pool_db, first["id"], "blocked")
    revision = (await repo.get_allocation(allocation_id))["revision"]

    assert (await repo.cancel_operation(second["id"]))["state"] == "cancelled"

    allocation = await repo.get_allocation(allocation_id)
    assert (allocation["desired_state"], allocation["revision"]) == ("absent", revision)
    assert await _retirement_holds(host_pool_db, second["id"]) == 0

    assert (await repo.cancel_operation(first["id"]))["state"] == "cancelled"
    allocation = await repo.get_allocation(allocation_id)
    assert (allocation["desired_state"], allocation["revision"]) == ("present", revision + 1)
