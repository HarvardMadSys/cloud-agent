"""The outcome a settlement stores: kept if it can be, and never in the way of the settlement.

What an expired lease makes of it is recorded in ``test_turn_endings.py``, and
``tests/integration/servers/test_lost_finish.py`` follows a chat whose finish was lost.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.integration.storage.test_turn_endings import _DELAYS_S, _Scene
from tests.support.row_records import recorder

from cloud_agent.domain.turn_endings import SettledOutcome

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SUCCESS = SettledOutcome("succeeded", "agent completed")
_NOT_DECIDED = (
    "Agent CLI context settled, but job finalization expired; the prompt was not replayed"
)


@pytest_asyncio.fixture(name="scene")
async def _scene(job_pool: Any) -> AsyncIterator[_Scene]:
    async with recorder(job_pool, delays_s=_DELAYS_S) as watched:
        yield _Scene(job_pool, watched)


async def _turn(scene: _Scene) -> dict[str, Any]:
    async with scene.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, detail, settled_outcome FROM agent_jobs WHERE id = $1", scene.turn["id"]
        )
    stored = row["settled_outcome"]
    return {**dict(row), "settled_outcome": None if stored is None else json.loads(stored)}


async def _store(scene: _Scene, value: str) -> None:
    async with scene.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET settled_outcome = $2::jsonb WHERE id = $1",
            scene.turn["id"],
            value,
        )


async def _refuse(scene: _Scene, when: str, how: str) -> None:
    """Have the database answer an update of a turn with an error, as a rule added later may."""
    async with scene.pool.acquire() as conn:
        await conn.execute(
            f"""
            CREATE FUNCTION refuse_outcome() RETURNS trigger LANGUAGE plpgsql
            AS $$ BEGIN RAISE EXCEPTION 'refused' USING ERRCODE = '{how}'; END $$;
            CREATE TRIGGER refuse_outcome BEFORE UPDATE ON agent_jobs FOR EACH ROW
            WHEN ({when}) EXECUTE FUNCTION refuse_outcome()
            """
        )


@pytest_asyncio.fixture(name="refuse")
async def _refusing(scene: _Scene) -> AsyncIterator[Any]:
    yield lambda when, how="P0001": _refuse(scene, when, how)
    async with scene.pool.acquire() as conn:
        await conn.execute("DROP FUNCTION IF EXISTS refuse_outcome() CASCADE")


async def test_a_settlement_stores_the_outcome_with_the_boundary(scene: _Scene) -> None:
    scene.decided = _SUCCESS
    await scene.later_turn("settled")
    assert await _turn(scene) == {
        "state": "running",
        "detail": None,
        "settled_outcome": {"state": "succeeded", "detail": "agent completed"},
    }
    # Sent again after a lost answer, it is answered with the same boundary.
    await scene.settle()
    assert (await _turn(scene))["state"] == "running"


async def test_a_finish_counts_more_than_the_outcome(scene: _Scene) -> None:
    scene.decided = _SUCCESS
    await scene.later_turn("settled")
    assert await scene.finish("failed", "said later")
    assert {**await _turn(scene), "settled_outcome": None} == {
        "state": "failed",
        "detail": "said later",
        "settled_outcome": None,
    }


@pytest.mark.parametrize("why", ["a character it cannot store", "a rule"])
async def test_an_outcome_the_database_refuses_leaves_the_settlement(
    scene: _Scene, refuse: Any, why: str, caplog: pytest.LogCaptureFixture
) -> None:
    await scene.later_turn("admitted")
    if why == "a rule":
        await refuse("NEW.settled_outcome IS NOT NULL")
        scene.decided = _SUCCESS
    else:
        # The API replaces such text; this is the store's own guard.
        scene.decided = SettledOutcome("succeeded", "one\x00two")

    await scene.settle()

    assert "agent_settled_outcome_not_stored" in caplog.text
    assert (await _turn(scene))["settled_outcome"] is None
    group = await scene.store.sandbox.thread_sandbox(thread_id=scene.chat)
    assert group is not None and group["last_settled_job_id"] == scene.turn["id"]
    await scene.expire()
    await scene.reap("failed")
    assert (await _turn(scene))["detail"] == _NOT_DECIDED


async def test_an_outcome_the_reaper_may_not_write_counts_as_none(
    scene: _Scene, refuse: Any, caplog: pytest.LogCaptureFixture
) -> None:
    scene.decided = _SUCCESS
    await scene.later_turn("settled")
    await scene.expire()
    await refuse("NEW.state = 'succeeded'")

    await scene.reap("failed")

    assert "agent_settled_outcome_refused" in caplog.text
    assert (await _turn(scene))["detail"] == _NOT_DECIDED
    host = await scene.store.host_pool.get_host(host=scene.host)
    assert host is not None and host["slots_used"] == 0


@pytest.mark.parametrize("error", ["40P01", "55P03", "57014"])
async def test_an_error_that_may_pass_leaves_the_outcome_to_the_next_pass(
    scene: _Scene, refuse: Any, error: str
) -> None:
    """A deadlock, a lock that was not free and a statement that took too long."""
    scene.decided = _SUCCESS
    await scene.later_turn("settled")
    await scene.expire()
    await refuse("NEW.state = 'succeeded'", error)
    assert await scene.store.attempt_commands.reap_expired() == []
    assert (await _turn(scene))["state"] == "running"

    async with scene.pool.acquire() as conn:
        await conn.execute("DROP FUNCTION refuse_outcome() CASCADE")
    await scene.reap("succeeded")


@pytest.mark.parametrize(
    "stored",
    ['"succeeded"', "{}", '{"state": "paused"}', '{"state": ["succeeded"]}', "null", "[1]"],
)
async def test_an_outcome_in_another_form_counts_as_none(scene: _Scene, stored: str) -> None:
    """As a later release may leave it, if this one is started again."""
    await scene.later_turn("settled")
    await _store(scene, stored)
    await scene.expire()
    await scene.reap("failed")
    assert (await _turn(scene))["detail"] == _NOT_DECIDED


async def test_an_outcome_with_more_than_this_release_knows_is_read(scene: _Scene) -> None:
    await scene.later_turn("settled")
    await _store(scene, '{"state": "succeeded", "detail": 7, "events": 40}')
    await scene.expire()
    await scene.reap("succeeded")
    assert (await _turn(scene))["detail"] is None
