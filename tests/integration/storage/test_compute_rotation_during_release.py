"""A server is not released while its Host moves to a replacement node, nor moved while released."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_rotation import ready_slot, rig, run_all

from cloud_agent.application.compute import compute_steps
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderReceipt
from cloud_agent.schemas.compute import RetireComputeRequest, RotateComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _run_due(r, db) -> None:
    """Let every wait elapse once and run what is due then."""
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
        )
    while (operation := await r.repo.claim_operation(worker_id="release-test")) is not None:
        await r.worker.execute_claimed(operation)


async def _only(r, kind: str) -> dict:
    [operation] = await r.repo.list_operations(allocation_id=r.allocation_id, kinds=[kind])
    return operation


async def _moves(r) -> list[dict]:
    return await r.repo.list_operations(allocation_id=r.allocation_id, kinds=["rotate"])


def _lists_nodes(r, external_id: str, whole: bool) -> None:
    shown = r.cloud.experiments[external_id]
    r.cloud.experiments[external_id] = shown.model_copy(
        update={"scope_complete": whole, "state": "ready" if whole else "pending"}
    )


async def _released_with_its_extension_given_up(r, db) -> str:
    """Two hours before its lease ends, a server restarts, and its renewal went unanswered.

    The release was requested meanwhile and has not run: the renewal held it back until now.
    """
    server, _ = await ready_slot(r, db)
    experiment = server["external_id"]
    r.cloud.experiments[experiment] = r.cloud.experiments[experiment].model_copy(
        update={"expires_at": datetime.now(UTC) + timedelta(hours=2)}
    )
    await r.commands.queue_inspection(server, request_key="inspect:two-hours-left")
    await _run_due(r, db)
    r.cloud.extend = AsyncMock(
        side_effect=lambda ref, _request: ProviderReceipt(outcome="unknown", resource=ref)
    )
    await r.worker.reconciler.schedule()
    await _run_due(r, db)
    assert (await _only(r, "extend"))["result"]["external_pending"] is True

    server = await r.repo.get_allocation(r.allocation_id)
    await r.commands.retire(
        r.allocation_id,
        RetireComputeRequest(request_id="release", expected_revision=server["revision"]),
        actor="admin",
    )
    _lists_nodes(r, experiment, whole=False)
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW(),result=result || "
            "jsonb_build_object('extension_requested_at',(NOW()-INTERVAL '11 minutes')::text) "
            "WHERE kind='extend'"
        )
    extension = await r.repo.claim_operation(worker_id="release-test", kinds=("extend",))
    assert extension is not None
    await r.worker.execute_claimed(extension)
    assert (await _only(r, "extend"))["step"] == "extension_unconfirmed"
    assert (await _only(r, "retire"))["state"] == "pending"
    return experiment


async def test_a_server_being_released_is_not_moved_and_its_records_can_be_removed(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    experiment = await _released_with_its_extension_given_up(r, host_pool_db)

    for _ in range(3):
        # First the release has not run yet, then it waits for the node list.
        await r.worker.reconciler.schedule()
        assert await _moves(r) == []
        server = await r.repo.get_allocation(r.allocation_id)
        with pytest.raises(StorageConflict) as refused:
            await r.commands.rotate(
                r.allocation_id,
                RotateComputeRequest(request_id="move", expected_revision=server["revision"]),
                actor="admin",
            )
        assert refused.value.code is ConflictCode.RESOURCE_RETIRING
        await _run_due(r, host_pool_db)
        assert (await _only(r, "retire"))["state"] == "waiting"
    assert server["desired_state"] == "absent"

    _lists_nodes(r, experiment, whole=True)
    await run_all(r, host_pool_db)
    assert (await _only(r, "retire"))["state"] == "succeeded"
    server = await r.repo.get_allocation(r.allocation_id)
    await r.commands.remove_server(r.allocation_id, expected_revision=server["revision"])
    assert await r.repo.get_allocation(r.allocation_id) is None


@pytest.mark.parametrize("has_run", [False, True], ids=["queued", "waiting"])
async def test_a_server_whose_release_was_cancelled_is_moved_again(
    host_pool_db, host_pool_store, hosts, monkeypatch, has_run
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await _released_with_its_extension_given_up(r, host_pool_db)
    if has_run:
        await _run_due(r, host_pool_db)
    await r.worker.reconciler.schedule()
    assert await _moves(r) == []

    await r.repo.cancel_operation((await _only(r, "retire"))["id"])
    await r.worker.reconciler.schedule()

    [move] = await _moves(r)
    assert move["parameters"]["trigger"] == "renewal_refused"


ADMINISTRATORS = ("admin:owner", "token:ops", "admin-token")


async def _set_operation(db, operation: dict, state: str, result: dict | None = None) -> None:
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state=$2,result=$3::jsonb WHERE id=$1",
            operation["id"],
            state,
            json.dumps(result or {}),
        )


async def _request(r, kind: str, request_id: str, requested_by: str = "admin:owner") -> dict:
    """Ask the store directly, as the commands do once their own checks have passed."""
    return await r.repo.create_operation(
        request_id=request_id,
        fingerprint=request_id,
        kind=kind,
        allocation_id=r.allocation_id,
        parameters={},
        requested_by=requested_by,
    )


async def _offered(r) -> bool:
    """Whether the page offers the release."""
    servers = (await r.commands.servers())["allocations"]
    [server] = [server for server in servers if server["id"] == r.allocation_id]
    return "retire" in server["allowed_actions"]


@pytest.mark.parametrize(
    ("state", "result", "refusal"),
    [
        ("pending", {}, ConflictCode.ROTATION_IN_PROGRESS),
        ("running", {"hold_set": True}, ConflictCode.ROTATION_IN_PROGRESS),
        ("waiting", {}, ConflictCode.ROTATION_IN_PROGRESS),
        ("blocked", {"hold_set": True}, ConflictCode.ROTATION_IN_PROGRESS),
        ("running", {"source_stopping": True}, ConflictCode.ROTATION_SWITCHING),
        ("waiting", {"source_stopped": True, "rebound": True}, ConflictCode.ROTATION_SWITCHING),
        # Its worker, or a retry, asks for the release itself.
        ("waiting", {"rebound": True, "verified": True}, None),
        ("cancelled", {}, None),
        ("failed", {}, None),
        ("succeeded", {"rebound": True, "verified": True}, None),
        # Stopped where Cancel is refused: the only way not to keep both servers rented.
        ("blocked", {"source_stopping": True}, None),
        ("blocked", {"source_stopped": True, "rebound": True}, None),
    ],
)
async def test_a_release_is_refused_while_a_move_still_needs_the_server(
    host_pool_db, host_pool_store, hosts, monkeypatch, state, result, refusal
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await ready_slot(r, host_pool_db)
    await _set_operation(host_pool_db, await _request(r, "rotate", "move"), state, result)

    assert await _offered(r) is (refusal is None)
    if refusal is not None:
        with pytest.raises(StorageConflict) as refused:
            await _request(r, "retire", "release")
        assert refused.value.code is refusal
        return
    release = await _request(r, "retire", "release")
    assert release["state"] == "pending"
    # The same request again is the same release, whatever became of the move.
    await _set_operation(host_pool_db, (await _moves(r))[0], "waiting")
    assert (await _request(r, "retire", "release"))["id"] == release["id"]


async def test_an_ended_server_with_an_open_move_can_be_released(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await ready_slot(r, host_pool_db)
    await _request(r, "rotate", "move")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET observed_state='terminated' WHERE id=$1",
            r.allocation_id,
        )
    assert (await _request(r, "retire", "release"))["state"] == "pending"


@pytest.mark.parametrize(
    ("requested_by", "allowed"),
    [
        *((actor, True) for actor in ADMINISTRATORS),
        ("system:cloudlab-autoscaler", False),
        ("compute-rotation", False),
        ("compute-host-release", False),
    ],
)
async def test_only_an_administrator_releases_the_server_of_a_stuck_move(
    host_pool_db, host_pool_store, hosts, monkeypatch, requested_by, allowed
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await ready_slot(r, host_pool_db)
    move = await _request(r, "rotate", "move")
    await _set_operation(host_pool_db, move, "blocked", {"source_stopping": True})

    if allowed:
        assert (await _request(r, "retire", "release", requested_by))["state"] == "pending"
        return
    with pytest.raises(StorageConflict) as refused:
        await _request(r, "retire", "release", requested_by)
    assert refused.value.code is ConflictCode.ROTATION_SWITCHING


async def test_a_blocked_move_and_a_blocked_release_are_not_both_retried(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await ready_slot(r, host_pool_db)
    move = await _request(r, "rotate", "move")
    await _set_operation(host_pool_db, move, "blocked", {"source_stopping": True})
    release = await _request(r, "retire", "release")
    for state in ("pending", "blocked"):
        await _set_operation(host_pool_db, release, state)
        with pytest.raises(StorageConflict) as refused:
            await r.repo.retry_operation(move["id"])
        assert refused.value.code is ConflictCode.RESOURCE_RETIRING

    # The move cannot go on, so the release does.
    assert (await r.repo.retry_operation(release["id"]))["state"] == "pending"

    # As an older control plane left them: this move could be cancelled.
    await _set_operation(host_pool_db, release, "blocked")
    await _set_operation(host_pool_db, move, "blocked")
    with pytest.raises(StorageConflict) as refused:
        await r.repo.retry_operation(release["id"])
    assert refused.value.code is ConflictCode.ROTATION_IN_PROGRESS

    await r.repo.cancel_operation(release["id"])
    assert (await r.repo.retry_operation(move["id"]))["state"] == "pending"


@pytest.mark.parametrize("pair", ["both requested", "move retried", "release retried"])
async def test_a_move_and_a_release_asked_for_at_once_never_both_begin(
    host_pool_db, host_pool_store, hosts, monkeypatch, pair
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await ready_slot(r, host_pool_db)
    refusals = {
        ConflictCode.RESOURCE_RETIRING,
        ConflictCode.ROTATION_IN_PROGRESS,
        ConflictCode.ROTATION_SWITCHING,
    }
    for number in range(40):
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_compute_operations SET state='cancelled' "
                "WHERE state NOT IN ('succeeded','failed','cancelled')"
            )
        if pair == "both requested":
            asked = [
                _request(r, "rotate", f"move-{number}"),
                _request(r, "retire", f"release-{number}"),
            ]
        elif pair == "move retried":
            move = await _request(r, "rotate", f"move-{number}")
            await _set_operation(host_pool_db, move, "blocked", {"source_stopping": True})
            asked = [
                r.repo.retry_operation(move["id"]),
                _request(r, "retire", f"release-{number}"),
            ]
        else:
            release = await _request(r, "retire", f"release-{number}")
            await _set_operation(host_pool_db, release, "failed")
            asked = [
                _request(r, "rotate", f"move-{number}"),
                r.repo.retry_operation(release["id"]),
            ]
        # Either may reach the store first.
        outcomes = await asyncio.gather(*asked[:: 1 if number % 2 else -1], return_exceptions=True)

        refused = [outcome for outcome in outcomes if isinstance(outcome, StorageConflict)]
        begun = [outcome for outcome in outcomes if isinstance(outcome, dict)]
        assert (len(begun), len(refused)) == (1, 1), outcomes
        assert refused[0].code in refusals


async def test_releasing_the_old_server_of_a_stuck_move_waits_until_its_sandboxes_are_gone(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """The Host is bound to a replacement that never started; the old node has the original files."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    server, _ = await ready_slot(r, host_pool_db)
    alerts: list[tuple[str, str]] = []

    async def deliver(event, details):
        alerts.append((event, details["reason"]))

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    r.nodes.holding.add("first-node")
    monkeypatch.setattr(r.nodes, "deploy", AsyncMock(side_effect=RuntimeError("a defect")))
    await _request(r, "rotate", "move")
    await run_all(r, host_pool_db)
    [move] = await _moves(r)
    assert move["state"] == "blocked"
    assert move["result"]["rebound"]
    assert not move["result"].get("verified")
    alerts.clear()

    server = await r.repo.get_allocation(r.allocation_id)
    assert await _offered(r)
    await r.commands.retire(
        r.allocation_id,
        RetireComputeRequest(request_id="release", expected_revision=server["revision"]),
        actor="admin:owner",
    )

    # The move ended Docker there. The release waits, says so and alerts once.
    for _ in range(8):
        await _run_due(r, host_pool_db)
        assert (await _only(r, "retire"))["state"] == "waiting"
    assert alerts == [("compute_operation_failing", "retire waits: host_quiesce_failed")]

    # An administrator starts it: the scan finds what the node still holds.
    r.nodes.start_docker("first-node")
    await _run_due(r, host_pool_db)
    release = await _only(r, "retire")
    assert release["state"] == "blocked"
    assert release["result"]["blocked_reasons"][0]["code"] == "inventory_not_empty"
    assert release["result"]["inventory"][0]["retained_containers"] == 1
    await r.repo.retry_operation(release["id"])
    await _run_due(r, host_pool_db)
    assert (await _only(r, "retire"))["state"] == "blocked"
    assert (await r.repo.get_allocation(r.allocation_id))["release_committed_at"] is None
    assert r.cloud.released == []

    # Once they are saved and removed, the release ends and the move can be cancelled.
    r.nodes.holding.discard("first-node")
    await r.repo.retry_operation(release["id"])
    await run_all(r, host_pool_db)
    assert (await _only(r, "retire"))["state"] == "succeeded"
    assert r.cloud.released == [server["external_id"]]
    assert (await r.repo.cancel_operation(move["id"]))["state"] == "cancelled"
    await run_all(r, host_pool_db)
    replacement = await r.repo.get_allocation(move["result"]["candidate"]["id"])
    assert (replacement["observed_state"], replacement["desired_state"]) == ("ready", "present")
    assert [host["host"] for host in replacement["hosts"]] == [move["result"]["slot"]["host"]]
    assert r.cloud.released == [server["external_id"]]
