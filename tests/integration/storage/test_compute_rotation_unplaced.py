"""A replacement that CloudLab removes without an answer that proves it, and the looks that follow.

CloudLab accepts an experiment before it places a node in it. One that it cannot place it fails a
minute later and removes on its own. It may refuse the DELETE with 400 meanwhile, and then answers
404 to every read.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from tests.integration.storage.test_compute_rotation_capacity import move, rig, settle
from tests.support.compute_rotation import rotation_of

from cloud_agent.application import compute_gone
from cloud_agent.ports.external.compute_provider import ProviderReceipt
from cloud_agent.providers.compute.cloudlab import CloudLabProvider

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class Portal:
    """The Portal's answers about the one experiment it could not place, through the real adapter.

    ``reads`` are its states in turn, and 404 after them. ``deletes`` are the answers to a DELETE;
    the last one stays. The list shows it while ``listed``.
    """

    def __init__(self, reads: list[str], deletes: list[int]) -> None:
        self.external_id = str(uuid4())
        self.reads, self.deletes = iter(reads), deletes
        self.listed = False
        self.list_status = 200
        self.seen: list[str] = []
        resolver = AsyncMock()
        resolver.resolve.return_value = "synthetic-token"
        self.adapter = CloudLabProvider(
            api_url=lambda: "https://portal.example.org/v1",
            resolver=resolver,
            client=httpx.AsyncClient(transport=httpx.MockTransport(self._respond)),
        )

    def _respond(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        shown = {
            "id": self.external_id,
            "project": "lab",
            "status": "provisioning",
            "expires_at": "2099-01-01T00:00:00+00:00",
        }
        if path.endswith("/profiles/"):
            return httpx.Response(
                200, json={"profiles": [{"name": "cloud-agent-node", "project": "lab"}]}
            )
        if request.method == "POST":
            assert json.loads(request.content)["bindings"]["phystype"] == "t1"
            return httpx.Response(201, json={"id": self.external_id})
        if path.endswith("/experiments/"):
            self.seen.append("list")
            return httpx.Response(
                self.list_status, json={"experiments": [shown] if self.listed else []}
            )
        self.seen.append(request.method)
        if request.method == "DELETE":
            status = self.deletes.pop(0) if len(self.deletes) > 1 else self.deletes[0]
            return httpx.Response(status, json={"error": "refused"} if status != 204 else None)
        state = next(self.reads, None)
        if state is None:
            return httpx.Response(404, json={"error": "No such experiment"})
        return httpx.Response(200, json={**shown, "status": state})

    def answer_for_t1(self, cloud, monkeypatch) -> None:
        """Take over every request about the replacement of type ``t1``."""

        def about(name):
            original = getattr(cloud, name)

            async def call(subject, *args):
                if name == "acquire":
                    mine = subject.config["bindings"]["phystype"] == "t1"
                else:
                    mine = subject.external_id == self.external_id
                return await getattr(self.adapter if mine else cloud_own, name)(subject, *args)

            cloud_own = type("Own", (), {name: staticmethod(original)})
            return call

        for name in ("acquire", "inspect", "release", "still_lists"):
            monkeypatch.setattr(cloud, name, about(name))


async def moved(r, db) -> dict:
    await move(r)
    await settle(r, db)
    rotation = await rotation_of(r, r.allocation_id)
    assert rotation["state"] == "succeeded", (rotation["step"], rotation["message"])
    return rotation


@pytest.mark.parametrize(
    ("reads", "deletes", "proved"),
    [
        pytest.param(["provisioning"], [404], False, id="gone-before-its-failure-was-read"),
        pytest.param([], [404], False, id="gone-before-the-first-read"),
        pytest.param(["provisioning", "failed"], [400], False, id="delete-refused-then-gone"),
        pytest.param(
            ["provisioning"] + ["failed"] * 4, [400, 204], True, id="refused-then-deleted"
        ),
        pytest.param(["provisioning", "failed"], [204], True, id="deleted"),
    ],
)
async def test_a_replacement_cloudlab_could_not_place_gives_way_to_the_next_type(
    host_pool_db, host_pool_store, hosts, monkeypatch, reads, deletes, proved
):
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    portal = Portal(reads, deletes)
    portal.answer_for_t1(r.cloud, monkeypatch)
    rotation = await moved(r, host_pool_db)

    [attempt] = rotation["result"]["attempts"]
    assert (attempt["node_type"], attempt["class"], attempt["code"]) == (
        "t1",
        "no_capacity",
        "resource_failed",
    )
    given_up = await r.repo.get_allocation(attempt["candidate"])
    assert given_up["observed_state"] == "terminated"
    assert given_up["provider_state"] == (
        "delete_acknowledged" if proved else "not_found_after_delete"
    )
    # Without a proof the experiment is looked for afterwards.
    looked_for = await r.repo.taken_as_gone(given_up["id"])
    assert [e["resource_ref"]["external_id"] for row in looked_for for e in row["entries"]] == (
        [] if proved else [portal.external_id]
    )


async def test_the_move_goes_on_when_the_answer_to_a_delete_is_lost(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """The replacement had a node, and its release read it before it sent the DELETE."""
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    r.nodes.fail_final_copy = True
    release = r.cloud.release

    async def lost(ref, intent):
        await release(ref, intent)
        return ProviderReceipt(outcome="unknown", resource=ref)

    monkeypatch.setattr(r.cloud, "release", lost)
    rotation = await moved(r, host_pool_db)
    [attempt] = rotation["result"]["attempts"]
    given_up = await r.repo.get_allocation(attempt["candidate"])
    assert given_up["nodes"] and given_up["provider_state"] == "not_found_after_delete"
    [discard] = await r.repo.list_operations(allocation_id=given_up["id"], kinds=["discard"])
    assert discard["result"]["release_evidence"]["source"] == "not_found_after_delete"
    assert len(await r.repo.taken_as_gone(given_up["id"])) == 1


async def test_a_server_taken_as_gone_by_mistake_is_found_reported_and_deleted(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    alerts: list[str] = []

    async def deliver(event, details):
        alerts.append(details["reason"])

    clock = [datetime.now(UTC)]
    monkeypatch.setattr("cloud_agent.application.compute_steps.deliver_event", deliver)
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    # It lives, although a read says 404 and the DELETE is refused.
    portal = Portal(["provisioning"], [400, 400, 204])
    portal.listed = True
    portal.answer_for_t1(r.cloud, monkeypatch)
    rotation = await moved(r, host_pool_db)
    given_up = rotation["result"]["attempts"][0]["candidate"]
    monkeypatch.setattr(compute_gone, "_now", lambda: clock[0])
    monkeypatch.setattr("cloud_agent.application.compute_reconcile._now", lambda: clock[0])

    async def look(after: timedelta) -> tuple[str, list[str]]:
        """What the scheduler's next pass that much later has CloudLab asked."""
        clock[0] += after
        portal.seen.clear()
        await r.worker.reconciler.schedule()
        await settle(r, host_pool_db)
        looks = [
            operation
            for operation in await r.repo.list_operations(allocation_id=given_up, kinds=["inspect"])
            if operation["parameters"].get("looks_for_gone")
        ]
        return (looks[0]["state"] if looks else ""), list(portal.seen)

    def reported() -> int:
        return sum("lists a server again" in reason for reason in alerts)

    assert await look(timedelta(seconds=30)) == ("", [])
    # Found: reported, and deleted once more, which CloudLab refuses.
    assert await look(timedelta(minutes=5)) == ("failed", ["list", "DELETE"])
    assert reported() == 1
    # A list that cannot be read ends nothing.
    portal.list_status = 500
    assert await look(timedelta(minutes=5)) == ("failed", ["list"])
    portal.list_status = 200
    assert await look(timedelta(minutes=70)) == ("succeeded", ["list", "DELETE"])
    assert reported() == 1
    # Now the DELETE was acknowledged, so the watch is over and the records may go.
    portal.listed = False
    assert (await look(timedelta(minutes=5)))[1] == []
    assert await r.repo.get_allocation(given_up) is None


async def test_the_records_stay_until_an_hour_of_looks_found_nothing(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    portal = Portal(["provisioning"], [404])
    portal.answer_for_t1(r.cloud, monkeypatch)
    rotation = await moved(r, host_pool_db)
    given_up = rotation["result"]["attempts"][0]["candidate"]
    async with host_pool_db.acquire() as conn:
        # Its records would go at once if nothing looked for it.
        await conn.execute(
            """UPDATE agent_compute_allocations
               SET release_committed_at=NOW()-INTERVAL '2 hours',
                   observed_at=NOW()-INTERVAL '2 hours' WHERE id=$1""",
            given_up,
        )
    start = datetime.now(UTC)
    looks = []
    for minutes in (3, 30, 61, 66):
        now = start + timedelta(minutes=minutes)
        monkeypatch.setattr(compute_gone, "_now", lambda now=now: now)
        monkeypatch.setattr("cloud_agent.application.compute_reconcile._now", lambda now=now: now)
        portal.seen.clear()
        await r.worker.reconciler.schedule()
        await settle(r, host_pool_db)
        looks.append((list(portal.seen), await r.repo.get_allocation(given_up) is not None))
    assert looks == [(["list"], True), (["list"], True), (["list"], True), ([], False)]
