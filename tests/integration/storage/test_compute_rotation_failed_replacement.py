"""A failed replacement is given up only when the old server still has every sandbox."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from tests.integration.storage.test_compute_rotation_cancel import SILENT, move as move
from tests.support.compute_rotation import rotation_of

from cloud_agent.application import compute_rotation, compute_steps
from cloud_agent.application.compute_clock import now
from cloud_agent.ports.errors import ConflictCode
from cloud_agent.ports.external.compute_provider import ProviderError

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture
def alerts(monkeypatch) -> list[tuple[str, str]]:
    sent = []

    async def deliver(event, fields):
        sent.append((event, fields["reason"]))

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    return sent


@pytest.fixture(params=["before-the-stop", "after-the-stop"])
def failing(move, monkeypatch, request):
    """The copy to the first replacement breaks, and the old Host goes on or is started again."""
    move.breaks_final = request.param == "after-the-stop"
    if not move.breaks_final:
        monkeypatch.setattr(compute_rotation, "_PRECOPY_FRESHNESS", timedelta(0))
    transfer = move.r.nodes.transfer

    async def refused(source, target, *args, final, **kwargs):
        if target.display_name == "t1-node" and final == move.breaks_final:
            raise ProviderError("transfer_failed", "The copy broke")
        return await transfer(source, target, *args, final=final, **kwargs)

    move.r.nodes.transfer = refused
    return move


def _no_answer(move):
    inventory = move.r.nodes.inventory

    async def silent(node, *args, **kwargs):
        if node.display_name == "first-node":
            raise ProviderError("ssh_connection_failed", "SSH verification failed")
        return await inventory(node, *args, **kwargs)

    move.r.nodes.inventory = silent


@pytest.mark.parametrize("answer", ["another-container", "no-answer"])
async def test_a_failed_replacement_is_kept_while_the_old_server_lacks_a_sandbox(
    failing, alerts, answer
):
    """Its Host sends heartbeats all the time."""
    inventory = failing.r.nodes.inventory
    if answer == "no-answer":
        _no_answer(failing)
    else:
        failing.r.nodes.container_ids = ("container-left",)

    rotation = await failing.settle()

    assert (rotation["state"], failing.released()) == ("blocked", 0)
    [reason] = rotation["result"]["blocked_reasons"]
    assert reason["code"] == SILENT
    what = "over SSH" if answer == "no-answer" else "container-sa"
    assert what in reason["message"]
    [alert] = [why for event, why in alerts if event == "compute_rotation_blocked"]
    assert what in alert
    # A retry asks again. It does not go on to a last copy, which deletes what is missing there.
    copies = failing.r.nodes.calls.count(("transfer-final", "first-node->t1-node"))
    await failing.r.repo.retry_operation(rotation["id"])
    assert (await failing.settle())["state"] == "blocked"
    assert failing.r.nodes.calls.count(("transfer-final", "first-node->t1-node")) == copies
    assert failing.released() == 0

    assert await failing.cancel() is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED
    # It has them again: the replacement is given up, and the next type takes the Host over.
    failing.r.nodes.inventory = inventory
    failing.r.nodes.container_ids = ("container-sandbox",)
    await failing.r.repo.retry_operation(rotation["id"])
    rotation = await failing.settle()
    assert rotation["state"] == "succeeded", rotation
    [attempt] = rotation["result"]["attempts"]
    assert (attempt["node_type"], attempt["class"]) == ("t1", "switch_failed")


async def test_a_failed_replacement_is_given_up_at_once_when_nothing_is_missing(failing, alerts):
    rotation = await failing.settle()
    assert rotation["state"] == "succeeded", rotation
    assert len(rotation["result"]["attempts"]) == 1
    assert [event for event, _ in alerts if event == "compute_rotation_blocked"] == []


async def test_a_sandbox_missing_for_a_moment_stops_nothing(failing):
    """A chat that is started again is recorded before Docker lists its new container."""
    inventory, answers = failing.r.nodes.inventory, []

    async def missing_at_first(node, *args, **kwargs):
        found = await inventory(node, *args, **kwargs)
        answers.append(found)
        return found.model_copy(update={"container_ids": ()}) if len(answers) <= 2 else found

    failing.r.nodes.inventory = missing_at_first
    assert (await failing.settle())["state"] == "succeeded"


async def test_an_administrator_confirms_and_the_replacement_is_released(failing):
    failing.r.nodes.container_ids = ()
    await failing.settle()
    assert await failing.cancel(SILENT) is None
    assert failing.released() == 1


@pytest.mark.parametrize("ended", [False, True], ids=["old-server-runs", "old-server-ended"])
async def test_a_kept_replacement_is_brought_up_again_every_day(move, alerts, ended):
    if ended:
        await move.machine_ends("ended")
        await move.settle()
    else:
        await move.in_state("blocked")
        await move.machine_ends("silent")
        assert await move.cancel() is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED
    remind = move.r.reconciler.rotation.ended_source.remind_of_kept

    async def pass_after(days: float) -> int:
        snapshot = await move.r.repo.scheduling_inventory()
        await remind(snapshot.kept_moves, snapshot.allocations, now() + timedelta(days=days))
        return len([event for event, _ in alerts if event == "compute_rotation_copy_kept"])

    assert [await pass_after(days) for days in (0.5, 1.1, 1.5, 2.2)] == [0, 1, 1, 2]
    reason = (await rotation_of(move.r, move.r.allocation_id))["result"]["last_copy"]["reason"]
    assert await move.cancel(reason) is None
    assert await pass_after(9) == 2


async def test_the_scheduler_brings_kept_replacements_up(move, monkeypatch):
    remind = AsyncMock()
    monkeypatch.setattr(move.r.reconciler.rotation.ended_source, "remind_of_kept", remind)
    await move.r.reconciler.schedule()
    remind.assert_awaited_once()
