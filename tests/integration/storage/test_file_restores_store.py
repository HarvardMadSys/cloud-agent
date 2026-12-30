"""Restores of a sandbox's files: one row per request, and one note per agent."""

from __future__ import annotations

import asyncio

import pytest
from tests.integration.storage.test_unadmitted_turn_sandbox import _first_turn
from tests.support.agent_jobs import give_back, reserve_shared_chat
from tests.support.follow_ups import append_follow_up
from tests.support.session_forks import (
    claim_shared,
    follow_up_turn,
    fork_of,
    hosts_can_copy_workspaces,
    materialized,
    reserve_follow_up,
    run_turn,
)

from cloud_agent.application.workspace.file_restores import record_ended_restore
from cloud_agent.application.workspace.sandbox_incidents import sandbox_notes
from cloud_agent.domain.file_restores import asked_at, was_given_up
from cloud_agent_shared.sandbox_incidents import FILES_RESTORED_KIND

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
            job_store,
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


async def test_the_restores_that_their_host_refuses_from_now_on_are_closed(job_store):
    """What came of one that the host cannot tell of stays unknown, to agents too."""
    job, claim, sandbox_id = await _chat(job_store)
    restores = job_store.file_restores
    assert not (await restores.asked_so_far(sandbox_id=sandbox_id)).unanswered
    first, second, _done, last = [
        asked_at((await _begin(job_store, job, sandbox_id, restore_id)).restore)
        for restore_id in ("r1", "r2", "r3", "r4")
    ]
    await restores.finish(
        restore_id="r3", thread_id=job["thread_id"], before_point=BEFORE, result=_DONE, told=False
    )
    asked = await restores.asked_so_far(sandbox_id=sandbox_id)
    assert asked.unanswered
    assert asked.until > last

    await restores.close_unanswered(thread_id="athr_other", since=0, until=last)
    await restores.close_unanswered(thread_id=job["thread_id"], since=first, until=last - 1)
    rows = await restores.newest(sandbox_id=sandbox_id, limit=5)
    assert [(row["id"], row["result"]) for row in rows] == [
        ("r4", None),
        ("r3", _DONE),
        ("r1", {"error": "unknown"}),
    ]
    assert second > first
    assert was_given_up(await restores.get(restore_id="r2", sandbox_id=sandbox_id))
    assert (await _told(job_store, job, claim)).count("not known whether that was done") == 2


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
    notes = await sandbox_notes(job_store, {**job, **claim, "thread_id": job["thread_id"]})
    text = notes.incidents_text()
    if not told:
        assert text == ""
        return
    assert "put the files in /workspace back to an earlier state" in text
    assert "12 file(s): `src/0.py`" in text
    assert "`src/9.py` and 2 more. Do not redo what they undid" in text


async def _told(job_store, job, claim) -> str:
    notes = await sandbox_notes(job_store, {**job, **claim, "thread_id": job["thread_id"]})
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


async def _restore(store, job, sandbox_id, files: int, *, ended=True):
    """One that changed as many ``files``, by which the notes tell it from the others."""
    await _begin(store, job, sandbox_id, f"r{files}")
    if ended:
        await _end(store, job, files)


async def _end(store, job, files: int):
    assert await store.file_restores.finish(
        restore_id=f"r{files}",
        thread_id=job["thread_id"],
        before_point=BEFORE,
        result={"changes": {"count": files, "paths": []}},
        told=True,
    )


async def _three_runs(pool, store, monkeypatch, *, ended=True):
    """The runs of a chat whose files were put back after each one, by restores 1, 2 and 3."""
    hosts_can_copy_workspaces(monkeypatch)
    job, claim, sandbox = await reserve_shared_chat(store)
    runs = []
    for files in (1, 2, 3):
        await _told(store, job, claim)
        await run_turn(store, job, claim, sandbox, context_status="new" if files == 1 else "live")
        runs.append(job)
        await _restore(store, job, sandbox["sandbox_id"], files, ended=ended)
        if files < 3:
            job, claim, sandbox = await follow_up_turn(pool, store, job, sandbox)
    return runs, sandbox["sandbox_id"]


async def _forked_and_told(store, monkeypatch, job, files, *, target="athr_fork", meanwhile=None):
    """Which restores a Fork of ``job`` with these ``files`` is told of; 0 is an unknown end."""
    own = files != "shared"
    operation = await fork_of(
        store, monkeypatch, job, target=target, idempotency_key=target, own_workspace=own
    )
    await materialized(store, operation, files=files if own else None)
    if meanwhile is not None:
        await meanwhile
    copy = await store.session_fork.finalize_session_fork(operation_id=operation["id"])
    assert copy
    return await _heard(store, target)


async def _heard(store, thread_id):
    untold = await store.sandbox_incidents.untold_incidents(
        thread_id=thread_id, kinds=[FILES_RESTORED_KIND], limit=50
    )
    return sorted(row["details"].get("files", 0) for row in (untold or {"rows": []})["rows"])


@pytest.mark.parametrize(
    ("run", "files", "told"),
    [
        (1, "shared", [1, 2, 3]),
        (1, "now", [1, 2, 3]),
        # The state that run 2 began with, and so on.
        (1, "point", [1]),
        (2, "shared", [2, 3]),
        (2, "now", [2, 3]),
        (2, "point", [2]),
        (3, "shared", [3]),
        (3, "now", [3]),
    ],
)
async def test_a_fork_is_told_of_the_restores_its_conversation_does_not_know(
    job_pool, job_store, monkeypatch, run, files, told
):
    """Its agent remembers edits that its files lack. The original has heard of 1 and 2."""
    runs, sandbox_id = await _three_runs(job_pool, job_store, monkeypatch)
    # Another chat's, once the files were copied.
    later = _restore(job_store, runs[0], sandbox_id, 4)
    heard = await _forked_and_told(job_store, monkeypatch, runs[run - 1], files, meanwhile=later)
    assert heard == told + ([4] if files == "shared" else [])
    assert await _heard(job_store, runs[0]["thread_id"]) == [1, 2, 3, 4], "nothing was sent here"


async def test_a_fork_at_a_point_is_told_of_a_restore_between_two_claims_of_the_next_run(
    job_pool, job_store, monkeypatch
):
    """The claim that ran took the point, so its files have been through the restore."""
    hosts_can_copy_workspaces(monkeypatch)
    first, claim, sandbox = await reserve_shared_chat(job_store)
    await run_turn(job_store, first, claim, sandbox)
    job = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id=first["user_id"], prompt="and then"
    )
    assert await give_back(job_store, await claim_shared(job_store))
    await _restore(job_store, first, sandbox["sandbox_id"], 1)
    claim, reserved = await reserve_follow_up(job_store, job, sandbox)
    await run_turn(job_store, job, claim, reserved, context_status="live")
    await _restore(job_store, first, sandbox["sandbox_id"], 2)
    assert await _forked_and_told(job_store, monkeypatch, first, "point") == [1]


@pytest.mark.parametrize("files", ["shared", "now"])
async def test_a_fork_is_told_of_a_restore_whose_end_is_not_known(
    job_pool, job_store, monkeypatch, files
):
    runs, _sandbox_id = await _three_runs(job_pool, job_store, monkeypatch, ended=False)
    assert await _forked_and_told(job_store, monkeypatch, runs[1], files) == [0, 0]
    await _end(job_store, runs[1], 2)
    # In the original's sandbox its end takes the note's place. A copy keeps what it was told.
    assert await _heard(job_store, "athr_fork") == ([0, 2] if files == "shared" else [0, 0])


@pytest.mark.parametrize("files", ["shared", "now"])
async def test_a_report_that_came_with_a_run_is_told_to_a_fork_of_it(
    job_pool, job_store, monkeypatch, files
):
    """The run's prompt said that the end was not known; its admission brought the end."""
    hosts_can_copy_workspaces(monkeypatch)
    job, claim, sandbox = await reserve_shared_chat(job_store)
    await _restore(job_store, job, sandbox["sandbox_id"], 1, ended=False)
    assert "not known whether" in await _told(job_store, job, claim)
    await _end(job_store, job, 1)
    await run_turn(job_store, job, claim, sandbox)
    assert await _forked_and_told(job_store, monkeypatch, job, files) == [1]


@pytest.mark.parametrize("files", ["shared", "now"])
async def test_a_fork_of_a_copy_is_told_of_the_restores_before_the_copy(
    job_pool, job_store, monkeypatch, files
):
    runs, _sandbox_id = await _three_runs(job_pool, job_store, monkeypatch)
    assert await _forked_and_told(job_store, monkeypatch, runs[2], "now", target="athr_a") == [3]
    async with job_pool.acquire() as conn:
        first = await conn.fetchval(
            "SELECT id FROM agent_jobs WHERE thread_id = 'athr_a' AND turn_no = 1"
        )
    copy = {"id": first, "user_id": runs[0]["user_id"]}
    heard = await _forked_and_told(job_store, monkeypatch, copy, files, target="athr_b")
    assert heard == [1, 2, 3]
    assert await _heard(job_store, "athr_a") == [3]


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
