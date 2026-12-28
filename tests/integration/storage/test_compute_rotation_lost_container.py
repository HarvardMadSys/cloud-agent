"""A container that the old server lost during a move is on the new server after it."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.integration.storage.test_compute_rotation_cancel import move as move
from tests.support.compute_rotation import rotation_of

from cloud_agent.application import compute_rotation, compute_steps
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.ports.external.host_bootstrap import HostInventory

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

CONTAINER = "container-sandbox"


class Dockers:
    """What Docker lists on each server, and what the copies between them make of it."""

    def __init__(self, nodes) -> None:
        self.listed = {"first-node": {CONTAINER}, "t1-node": {CONTAINER}}
        self.aside: set[str] = set()
        self.answers = True
        self.inner = nodes.transfer
        nodes.transfer, nodes.inventory = self.transfer, self.inventory
        self.nodes = nodes

    async def transfer(self, source, target, *args, final, keep=(), **kwargs):
        copied = await self.inner(source, target, *args, final=final, keep=keep, **kwargs)
        new = self.listed.setdefault(target.display_name, set())
        self.aside |= new & set(keep)
        # Docker's databases come from the source, so it lists what the source lists.
        self.listed[target.display_name] = set(self.listed[source.display_name])
        if not final:
            return copied
        back = tuple(sorted(self.aside & set(keep) - self.listed[target.display_name]))
        self.listed[target.display_name] |= set(back)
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
