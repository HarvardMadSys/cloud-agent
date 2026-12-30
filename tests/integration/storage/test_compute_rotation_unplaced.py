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

from cloud_agent.application.compute import compute_gone
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt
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
        self.list_status, self.create_status = 200, 201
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
            if self.create_status != 201:
                return httpx.Response(self.create_status, json={"error": "internal"})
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
    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    # It lives, although a read says 404 and the DELETE is refused.
    portal = Portal(["provisioning"], [400, 400, 204])
    portal.listed = True
    portal.answer_for_t1(r.cloud, monkeypatch)
    rotation = await moved(r, host_pool_db)
    given_up = rotation["result"]["attempts"][0]["candidate"]
    monkeypatch.setattr(compute_gone, "_now", lambda: clock[0])
    monkeypatch.setattr("cloud_agent.application.compute.compute_reconcile._now", lambda: clock[0])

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
        monkeypatch.setattr(
            "cloud_agent.application.compute.compute_reconcile._now", lambda now=now: now
        )
        portal.seen.clear()
        await r.worker.reconciler.schedule()
        await settle(r, host_pool_db)
        looks.append((list(portal.seen), await r.repo.get_allocation(given_up) is not None))
    assert looks == [(["list"], True), (["list"], True), (["list"], True), ([], False)]


@pytest.fixture
def alerts(monkeypatch) -> list[str]:
    """The reasons of the alerts sent."""
    sent: list[str] = []

    async def deliver(event, details):
        sent.append(details["reason"])

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    return sent


@pytest.mark.parametrize("reads", [[], ["provisioning"]], ids=["unknown", "shown-once"])
async def test_a_mistyped_experiment_is_never_taken_as_the_end_of_the_real_one(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts, reads
):
    """An administrator names the wrong UUID for a create whose answer was lost."""
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    portal = Portal(reads, [404])
    portal.create_status = 500
    portal.answer_for_t1(r.cloud, monkeypatch)
    monkeypatch.setattr(r.cloud, "recover_acquire", portal.adapter.recover_acquire)
    await move(r)
    await settle(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    candidate = rotation["result"]["candidate"]["id"]
    [acquired] = await r.repo.list_operations(allocation_id=candidate, kinds=["acquire"])
    assert acquired["state"] == "unknown"

    # The portal answers 404 for this UUID. The real experiment has another one.
    await r.repo.resolve_acquisition(operation_id=acquired["id"], external_id=portal.external_id)
    await settle(r, host_pool_db)

    [acquired] = await r.repo.list_operations(allocation_id=candidate, kinds=["acquire"])
    assert acquired["state"] == "blocked"
    given_up = await r.repo.get_allocation(candidate)
    assert given_up["observed_state"] != "terminated"
    assert await r.repo.taken_as_gone(candidate) == []
    assert (await rotation_of(r, r.allocation_id))["state"] == "blocked"
    assert alerts

    # Nor is it by the release of the replacement, once the move gives it up.
    await r.repo.retry_operation(rotation["id"])
    await settle(r, host_pool_db)
    [discard] = await r.repo.list_operations(allocation_id=candidate, kinds=["discard"])
    assert discard["state"] == "blocked"
    assert (await r.repo.get_allocation(candidate))["observed_state"] != "terminated"
    assert await r.repo.taken_as_gone(candidate) == []


async def _use_a_connection(db, r) -> None:
    """Have the server, and each replacement after it, use a saved account."""
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_connections
               (id,name,provider_id,secret_ciphertext,status)
               VALUES ('account','CloudLab','cloudlab','ciphertext','verified')"""
        )
        await conn.execute(
            "UPDATE agent_compute_allocations SET connection_id='account' WHERE id=$1",
            r.allocation_id,
        )


async def _save_credential(db, secret: str = "another-ciphertext") -> None:
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_connections SET revision=revision+1,secret_ciphertext=$1", secret
        )


@pytest.mark.parametrize("secret", ["another-ciphertext", "ciphertext"], ids=["new", "same"])
async def test_a_404_for_another_credential_does_not_end_a_server(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts, secret
):
    """A new name or a check of the account keeps its secret, and changes nothing."""
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    portal = Portal(["provisioning"], [404])
    portal.answer_for_t1(r.cloud, monkeypatch)
    await _use_a_connection(host_pool_db, r)
    inspect = r.cloud.inspect

    async def after_a_new_credential(ref):
        observation = await inspect(ref)
        if ref.external_id == portal.external_id:
            await _save_credential(host_pool_db, secret)
        return observation

    monkeypatch.setattr(r.cloud, "inspect", after_a_new_credential)
    await move(r)
    await settle(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    if secret == "ciphertext":
        assert rotation["state"] == "succeeded"
        return
    assert rotation["state"] == "blocked"
    candidate = rotation["result"]["candidate"]["id"]
    assert (await r.repo.get_allocation(candidate))["observed_state"] != "terminated"
    assert await r.repo.taken_as_gone(candidate) == []


@pytest.mark.parametrize(
    "code", ["request_rejected", "permission_denied", "temporarily_unavailable"]
)
async def test_a_404_after_a_refused_delete_does_not_end_a_replacement_that_had_a_node(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts, code
):
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    r.nodes.fail_final_copy = True
    inspect, refused = r.cloud.inspect, set()

    async def refuse(ref, intent):
        refused.add(ref.external_id)
        raise ProviderError(code, "refused", retryable=code == "temporarily_unavailable")

    async def no_longer_shown(ref):
        if ref.external_id in refused:
            raise ProviderError("resource_visibility_unknown", "not shown")
        return await inspect(ref)

    monkeypatch.setattr(r.cloud, "release", refuse)
    monkeypatch.setattr(r.cloud, "inspect", no_longer_shown)
    await move(r)
    await settle(r, host_pool_db)
    rotation = await rotation_of(r, r.allocation_id)
    candidate = rotation["result"]["candidate"]["id"]
    [discard] = await r.repo.list_operations(allocation_id=candidate, kinds=["discard"])
    assert discard["state"] == "blocked"

    await r.repo.retry_operation(discard["id"])
    await settle(r, host_pool_db)

    [discard] = await r.repo.list_operations(allocation_id=candidate, kinds=["discard"])
    assert (discard["state"], discard["result"]["blocked_reasons"][0]["code"]) == (
        "blocked",
        "resource_visibility_unknown",
    )
    assert await r.repo.taken_as_gone(candidate) == []


@pytest.mark.parametrize("why", ["http-403", "new-credential"])
async def test_a_watch_that_learns_nothing_alerts_and_keeps_the_records(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts, why
):
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    portal = Portal(["provisioning"], [404])
    portal.answer_for_t1(r.cloud, monkeypatch)
    await _use_a_connection(host_pool_db, r)
    rotation = await moved(r, host_pool_db)
    given_up = rotation["result"]["attempts"][0]["candidate"]
    if why == "http-403":
        portal.list_status = 403
    else:
        await _save_credential(host_pool_db)
    alerts.clear()
    start = datetime.now(UTC)
    told, kept = [], []
    for hours in (0.1, 1.5, 2.1, 2.3, 23.9, 24.1, 24.3):
        now = start + timedelta(hours=hours)
        monkeypatch.setattr(compute_gone, "_now", lambda now=now: now)
        monkeypatch.setattr(
            "cloud_agent.application.compute.compute_reconcile._now", lambda now=now: now
        )
        row = await r.repo.get_allocation(given_up)
        if row is not None and hours < 24.2:
            with pytest.raises(StorageConflict) as refusal:
                await r.repo.remove_allocation(
                    allocation_id=given_up, expected_revision=row["revision"]
                )
            assert refusal.value.code is ConflictCode.DELETION_NOT_CONFIRMED
        await r.worker.reconciler.schedule()
        await settle(r, host_pool_db)
        told.append(sum(portal.external_id in reason for reason in alerts))
        kept.append(bool(await r.repo.taken_as_gone(given_up)))
    assert told == [0, 0, 1, 1, 1, 1, 1]
    assert kept == [True, True, True, True, True, False, False]


async def test_a_watch_that_starts_again_alerts_again_when_no_list_can_be_read(
    host_pool_db, host_pool_store, hosts, monkeypatch, alerts
):
    r = await rig(host_pool_db, host_pool_store, hosts, monkeypatch)
    portal = Portal(["provisioning"], [400])
    portal.answer_for_t1(r.cloud, monkeypatch)
    await moved(r, host_pool_db)
    alerts.clear()
    start = datetime.now(UTC)
    told = []
    for hours, status, listed in (
        (0.1, 403, False),
        (2.1, 403, False),
        (2.3, 200, True),
        (2.5, 403, False),
        (4.5, 403, False),
    ):
        now = start + timedelta(hours=hours)
        monkeypatch.setattr(compute_gone, "_now", lambda now=now: now)
        monkeypatch.setattr(
            "cloud_agent.application.compute.compute_reconcile._now", lambda now=now: now
        )
        portal.list_status, portal.listed = status, listed
        await r.worker.reconciler.schedule()
        await settle(r, host_pool_db)
        told.append(sum("does not say" in reason for reason in alerts))
    assert told == [0, 1, 1, 1, 2]
