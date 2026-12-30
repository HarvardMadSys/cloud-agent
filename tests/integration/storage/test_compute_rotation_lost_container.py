"""A container that the old server lost during a move is on the new server after it."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.integration.storage.test_compute_rotation_cancel import move as move
from tests.support.compute_rotation import rotation_of
from tests.support.sandbox_deletions import request_delete, worker_fence

from cloud_agent.application.compute import compute_rotation, compute_steps
from cloud_agent.domain.compute import RECLAIMED_QUIET_SECONDS
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.ports.external.host_bootstrap import HostInventory

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

CONTAINER = "container-sandbox"


class Dockers:
    """What Docker lists on each server, and what the copies between them make of it."""

    def __init__(self, nodes) -> None:
        self.listed = {"first-node": {CONTAINER}, "t1-node": {CONTAINER}}
        #: What lies aside on the replacement, and the sandbox of each.
        self.aside: dict[str, str] = {}
        self.answers = True
        self.inner = nodes.transfer
        nodes.transfer, nodes.inventory = self.transfer, self.inventory
        nodes.containers_aside = self.containers_aside
        self.nodes = nodes

    async def containers_aside(self, node):
        return dict(self.aside)

    async def transfer(self, source, target, *args, final, keep=(), **kwargs):
        copied = await self.inner(source, target, *args, final=final, keep=keep, **kwargs)
        new = self.listed.setdefault(target.display_name, set())
        self.aside |= dict.fromkeys(new & set(keep), "sandbox")
        # Docker's databases come from the source, so it lists what the source lists.
        self.listed[target.display_name] = set(self.listed[source.display_name])
        if not final:
            return copied
        dropped = self.listed[target.display_name] | set(kwargs.get("deleted", ()))
        self.aside = {name: of for name, of in self.aside.items() if name not in dropped}
        back = tuple(sorted(self.aside.keys() & set(keep)))
        self.listed[target.display_name] |= set(back)
        for name in back:
            del self.aside[name]
        return copied.model_copy(update={"put_back": back})

    async def inventory(self, node, profile, intent, recorded=None):
        name = node.display_name
        if name == "first-node" and not self.answers:
            raise ProviderError("ssh_connection_failed", "SSH verification failed")
        assert name not in self.nodes.docker_stopped
        ids = tuple(sorted(self.listed.get(name, ())))
        return HostInventory(complete=True, retained_containers=len(ids), container_ids=ids)


@pytest.fixture
def alerts(monkeypatch) -> list[str]:
    sent = []

    async def deliver(event, fields):
        if event == "compute_rotation_containers_missing":
            sent.append(fields["reason"])

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    return sent


@pytest.fixture(params=["copy-is-fresh", "copied-again-before-the-stop"])
def dockers(move, monkeypatch, request) -> Dockers:
    if request.param != "copy-is-fresh":
        monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    return Dockers(move.r.nodes)


async def test_a_container_lost_after_the_first_copy_goes_on_with_the_new_server(
    move, dockers, alerts
):
    dockers.listed["first-node"] = set()

    rotation = await move.settle()

    assert rotation["state"] == "succeeded", rotation
    assert dockers.listed["t1-node"] == {CONTAINER}
    [why] = alerts
    assert CONTAINER[:12] in why and "without later changes" in why
    assert why in rotation["message"]


async def test_a_container_whose_chat_was_deleted_does_not_come_back(move, dockers, alerts):
    dockers.listed["first-node"] = set()
    await move.sql("UPDATE agent_sandboxes SET deletion_state='pending'")

    assert (await move.settle())["state"] == "succeeded"

    assert dockers.listed["t1-node"] == set()
    assert alerts == []


@pytest.mark.parametrize("deleted", [False, True], ids=["resumed", "deleted"])
async def test_what_an_earlier_move_set_aside_stays_until_its_chat_is_deleted(
    move, dockers, alerts, deleted
):
    """The chat goes on with a new container, so its earlier one is recorded nowhere."""
    dockers.aside = {"container-before": "sandbox"}
    if deleted:
        assert await request_delete(move.store, "sandbox", discard=True) == "accepted"
        claim = await move.store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
        assert await move.store.sandbox.complete_admin_sandbox_discard(**worker_fence(claim))
        dockers.listed["first-node"] = set()

    assert (await move.settle())["state"] == "succeeded"

    assert dockers.aside == ({} if deleted else {"container-before": "sandbox"})
    assert alerts == []


async def test_a_deletion_under_way_leaves_what_lies_aside_to_the_new_host(move, dockers):
    dockers.aside = {"container-before": "sandbox", "container-erased": "sandbox-erased"}
    assert await request_delete(move.store, "sandbox", discard=True) == "accepted"

    assert (await move.settle())["state"] == "succeeded"

    assert dockers.aside == {"container-before": "sandbox"}


async def test_a_container_that_no_copy_brought_does_not_stop_the_move(move, dockers, alerts):
    dockers.listed = {"first-node": set(), "t1-node": set()}

    assert (await move.settle())["state"] == "succeeded"
    assert alerts == []


async def test_without_an_answer_every_recorded_container_is_kept(move, dockers, alerts):
    dockers.listed["first-node"] = set()
    dockers.answers = False
    asked = []
    inner = dockers.inner

    async def sees(*args, keep=(), **kwargs):
        asked.append(tuple(keep))
        # It answers again once the Host is to be verified and the old server released.
        dockers.answers = kwargs["final"]
        return await inner(*args, keep=keep, **kwargs)

    dockers.inner = sees

    assert (await move.settle())["state"] == "succeeded"
    assert asked and set(asked) == {(CONTAINER,)}
    assert dockers.listed["t1-node"] == {CONTAINER}
    assert (await rotation_of(move.r, move.r.allocation_id))["result"]["copy_notes"] == alerts[0]


@pytest.mark.parametrize("answers", [True, False], ids=["lost-there", "no-answer"])
@pytest.mark.parametrize("finished", [False, True], ids=["requested", "finished"])
async def test_a_chat_deleted_while_the_old_host_stops_does_not_come_back(
    move, dockers, alerts, answers, finished
):
    """The Host serves deletions until it has stopped, after the containers to keep were listed."""
    dockers.listed["first-node"] = set()
    dockers.answers = answers
    stop = move.r.nodes.stop

    async def deletes_until_it_stops(*args):
        assert await request_delete(move.store, "sandbox", discard=True) == "accepted"
        if finished:
            claim = await move.store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
            assert await move.store.sandbox.complete_admin_sandbox_discard(**worker_fence(claim))
        await stop(*args)
        dockers.answers = True

    move.r.nodes.stop = deletes_until_it_stops

    assert (await move.settle())["state"] == "succeeded"
    assert dockers.listed["t1-node"] == set()
    assert alerts == []


async def _finish_deletion(move, dockers) -> None:
    """The worker asks the Host, which now has the container on its new server."""
    claim = await move.store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
    assert claim["container_id"] == CONTAINER
    node = (await move.hosts.get_host(host=claim["host"]))["compute_node_id"]
    assert node != move.source["nodes"][0]["id"]
    dockers.listed["t1-node"].remove(claim["container_id"])
    assert await move.store.sandbox.complete_admin_sandbox_discard(**worker_fence(claim))


async def test_a_chat_deleted_during_the_last_copy_is_deleted_on_the_new_server(move, dockers):
    dockers.listed["first-node"] = set()
    inner = dockers.inner

    async def deleted_meanwhile(*args, final, **kwargs):
        if final:
            assert await request_delete(move.store, "sandbox", discard=True) == "accepted"
        return await inner(*args, final=final, **kwargs)

    dockers.inner = deleted_meanwhile

    assert (await move.settle())["state"] == "succeeded"
    assert dockers.listed["t1-node"] == {CONTAINER}
    await _finish_deletion(move, dockers)


async def test_the_old_servers_end_does_not_complete_a_deletion_before_the_name_moves(
    move, dockers
):
    """The replacement has the container by then, and no Host has been asked to delete it."""
    dockers.listed["first-node"] = set()
    rebind = move.r.repo.rebind_slot_host
    looked = []

    async def the_old_server_ends_first(**kwargs):
        assert await request_delete(move.store, "sandbox", discard=True) == "accepted"
        await move.machine_ends("ended")
        await move.sql("UPDATE agent_runner_hosts SET last_heartbeat_at=NOW()-INTERVAL '1 day'")
        claim = await move.store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
        gone = {"reclaimed_quiet_seconds": RECLAIMED_QUIET_SECONDS}
        looked.append(
            await move.store.sandbox.complete_admin_sandbox_discard(**worker_fence(claim), **gone)
        )
        await move.sql(
            "UPDATE agent_sandboxes SET deletion_retry_exhausted_at=NOW(),"
            "deletion_claim_expires_at=NULL"
        )
        looked.append(await move.store.sandbox.recover_reclaimed_admin_sandbox_discard(**gone))
        await move.sql("UPDATE agent_sandboxes SET deletion_retry_exhausted_at=NULL")
        await rebind(**kwargs)

    move.r.repo.rebind_slot_host = the_old_server_ends_first

    await move.settle()
    assert looked == [False, False]
    assert dockers.listed["t1-node"] == {CONTAINER}
    await _finish_deletion(move, dockers)


async def test_a_container_that_nothing_is_left_of_is_named(move, dockers, alerts):
    dockers.listed["first-node"] = set()
    inner = dockers.inner

    async def without_a_copy(*args, final, **kwargs):
        copied = await inner(*args, final=final, **kwargs)
        dockers.aside.clear()
        return copied.model_copy(update={"gone": (CONTAINER,), "classic_store": True})

    dockers.inner = without_a_copy

    assert (await move.settle())["state"] == "succeeded"
    [why] = alerts
    assert CONTAINER[:12] in why and "does not have either" in why and "overlay2" in why
