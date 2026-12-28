"""Restores of a sandbox's files: one row per request, and one note per agent."""

from __future__ import annotations

import asyncio

import pytest
from tests.integration.storage.test_unadmitted_turn_sandbox import _first_turn

from cloud_agent.application.file_restores import record_ended_restore
from cloud_agent.application.sandbox_incidents import sandbox_notes

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

POINT, BEFORE = "0123456789abcdef", "fedcba9876543210"
_DONE = {
    "changes": {"count": 11, "paths": [f"src/{n}.py" for n in range(11)]},
    "goes": {"count": 1, "paths": ["new.txt"]},
}


async def _begin(store, job, sandbox_id, restore_id="r1", **changed):
    return await store.file_restores.begin(
        **{
            "restore_id": restore_id,
            "sandbox_id": sandbox_id,
            "thread_id": job["thread_id"],
            "job_id": job["id"],
            "reverses": None,
            "point": POINT,
            **changed,
        }
    )


async def _chat(store):
    job, claim, sandbox = await _first_turn(store)
    return job, claim, sandbox["sandbox_id"]


async def test_a_request_is_recorded_once_and_finished_once(job_store):
    job, _claim, sandbox_id = await _chat(job_store)
    restores = job_store.file_restores
    begun = await _begin(job_store, job, sandbox_id)
    assert not begun.outdated
    assert (begun.restore["turn_no"], begun.restore["finished_at"]) == (1, None)
    assert not (await _begin(job_store, job, sandbox_id, point=BEFORE)).outdated

    finished = await restores.finish(
        restore_id="r1", thread_id=job["thread_id"], before_point=BEFORE, result=_DONE, told=True
    )
    again = await restores.finish(
        restore_id="r1", thread_id=job["thread_id"], before_point=None, result={}, told=True
    )
    assert again == finished
    assert (finished["point"], finished["before_point"], finished["result"]) == (
        POINT,
        BEFORE,
        _DONE,
    )
    await restores.drop(restore_id="r1")
    assert await restores.get(restore_id="r1", sandbox_id=sandbox_id) == finished
    assert await restores.get(restore_id="r1", sandbox_id="asbx_other") is None


async def test_only_a_chat_of_the_files_finishes_their_restore(job_store):
    """A copy of the files, in a sandbox of its own, still remembers the original's restore."""
    job, _claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    done = {"restore_id": "r1", "before_point": BEFORE, "result": _DONE, "told": True}
    assert await job_store.file_restores.finish(thread_id="athr_copy", **done) is None
    row = await job_store.file_restores.get(restore_id="r1", sandbox_id=sandbox_id)
    assert (row["before_point"], row["finished_at"]) == (None, None)
    assert await job_store.file_restores.finish(thread_id=job["thread_id"], **done)


async def test_a_run_after_an_unanswered_restore_brings_its_end(job_store):
    """The host reports it with the run's point: too late to repeat, but not to undo."""
    job, claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    await _begin(job_store, job, sandbox_id, "r2")
    assert (await _begin(job_store, job, sandbox_id)).outdated
    for _ in range(2):
        row = await record_ended_restore(
            job_store.file_restores,
            "r1",
            {"error": "unfinished_restore", "before": BEFORE},
            thread_id=job["thread_id"],
        )
        assert (row["before_point"], row["result"]["error"]) == (BEFORE, "unfinished_restore")
    text = await _told(job_store, job, claim)
    assert text.count("stopped half way") == 1
    # The other one's end is not known yet.
    assert text.count("not known whether that was done") == 1
    undo = await _begin(job_store, job, sandbox_id, "r3", reverses="r1", point=BEFORE)
    assert undo.restore["reverses"] == "r1"


async def test_a_request_that_did_nothing_is_forgotten(job_store):
    job, _claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    await job_store.file_restores.drop(restore_id="r1")
    assert await job_store.file_restores.newest(sandbox_id=sandbox_id, limit=5) == []
    assert (
        await job_store.file_restores.finish(
            restore_id="r1", thread_id=job["thread_id"], before_point=None, result={}, told=True
        )
        is None
    )


async def test_a_request_sent_twice_goes_once_both_were_refused(job_store):
    """Until then, the other one may be what did it."""
    job, _claim, sandbox_id = await _chat(job_store)
    restores = job_store.file_restores
    await _begin(job_store, job, sandbox_id)
    await _begin(job_store, job, sandbox_id)
    await restores.drop(restore_id="r1")
    assert await restores.get(restore_id="r1", sandbox_id=sandbox_id)
    await _begin(job_store, job, sandbox_id)
    await asyncio.gather(*(restores.drop(restore_id="r1") for _ in range(2)))
    assert await restores.newest(sandbox_id=sandbox_id, limit=5) == []


async def test_an_unfinished_request_comes_too_late_after_a_later_one(job_store):
    job, _claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    assert not (await _begin(job_store, job, sandbox_id)).outdated
    await _begin(job_store, job, sandbox_id, "r2")
    assert (await _begin(job_store, job, sandbox_id)).outdated
    await job_store.file_restores.finish(
        restore_id="r1", thread_id=job["thread_id"], before_point=BEFORE, result=_DONE, told=True
    )
    assert not (await _begin(job_store, job, sandbox_id)).outdated


@pytest.mark.parametrize("ran", [True, False])
async def test_an_unfinished_request_comes_too_late_after_a_run(job_store, job_pool, ran):
    """After the run, not its turn: that may have waited before, or be a copy a fork made since."""
    job, _claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    started, created = ("+", "-") if ran else ("-", "+")
    async with job_pool.acquire() as conn:
        await conn.execute(
            f"UPDATE agent_attempts SET started_at = now() {started} interval '1 minute' "
            "WHERE job_id = $1",
            job["id"],
        )
        await conn.execute(
            f"UPDATE agent_jobs SET created_at = now() {created} interval '1 minute' WHERE id = $1",
            job["id"],
        )
    assert (await _begin(job_store, job, sandbox_id)).outdated is ran


async def test_the_newest_restores_come_first(job_store):
    job, _claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    await job_store.file_restores.finish(
        restore_id="r1", thread_id=job["thread_id"], before_point=BEFORE, result=_DONE, told=True
    )
    await _begin(job_store, job, sandbox_id, "r2", reverses="r1", point=BEFORE)
    rows = await job_store.file_restores.newest(sandbox_id=sandbox_id, limit=5)
    assert [(row["id"], row["reverses"]) for row in rows] == [("r2", "r1"), ("r1", None)]


@pytest.mark.parametrize("told", [True, False])
async def test_the_agents_are_told_what_changed(job_store, told):
    job, claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    await job_store.file_restores.finish(
        restore_id="r1", thread_id=job["thread_id"], before_point=BEFORE, result=_DONE, told=told
    )
    notes = await sandbox_notes(
        job_store.sandbox_incidents, {**job, **claim, "thread_id": job["thread_id"]}
    )
    text = notes.incidents_text()
    if not told:
        assert text == ""
        return
    assert "put the files in /workspace back to an earlier state" in text
    assert "12 file(s): `src/0.py`" in text
    assert "`src/9.py` and 2 more. Do not redo what they undid" in text


async def _told(job_store, job, claim) -> str:
    notes = await sandbox_notes(
        job_store.sandbox_incidents, {**job, **claim, "thread_id": job["thread_id"]}
    )
    return notes.incidents_text()


async def test_the_agents_are_told_of_a_restore_until_its_end_is_known(job_store):
    """The note comes with the request, so nothing that stops this process can lose it."""
    job, claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    await _begin(job_store, job, sandbox_id)
    assert (await _told(job_store, job, claim)).count("not known whether that was done") == 1
    await job_store.file_restores.finish(
        restore_id="r1",
        thread_id=job["thread_id"],
        before_point=BEFORE,
        result={"error": "unfinished_restore"},
        told=True,
    )
    text = await _told(job_store, job, claim)
    assert "not known" not in text
    assert text.count("stopped half way") == 1


async def test_a_late_report_tells_the_time_of_the_restore(job_store, job_pool):
    job, claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_file_restores SET requested_at = '2026-01-02 03:04:05+00' WHERE id = 'r1'"
        )
    await job_store.file_restores.finish(
        restore_id="r1", thread_id=job["thread_id"], before_point=BEFORE, result=_DONE, told=True
    )
    assert "At 03:04 UTC the user put the files" in await _told(job_store, job, claim)


async def test_the_agents_are_not_told_of_a_request_that_was_refused(job_store):
    job, claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    await job_store.file_restores.drop(restore_id="r1")
    assert await _told(job_store, job, claim) == ""
    # The page may send it again under its id.
    await _begin(job_store, job, sandbox_id)
    assert (await _told(job_store, job, claim)).count("not known whether that was done") == 1


async def test_a_restore_is_no_incident_to_an_admin(job_store):
    job, _claim, sandbox_id = await _chat(job_store)
    await _begin(job_store, job, sandbox_id)
    await job_store.file_restores.finish(
        restore_id="r1", thread_id=job["thread_id"], before_point=BEFORE, result=_DONE, told=True
    )
    page = await job_store.admin_sandboxes.list_sandboxes(
        cursor=None, state="all", include_archived=True, limit=10
    )
    (row,) = [row for row in page.sandboxes if row.id == sandbox_id]
    assert row.last_incident is None
