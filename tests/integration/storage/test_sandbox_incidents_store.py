"""Real Postgres checks for sandbox incidents and the told-through cursor.

Each test is a way an incident could be lost, misplaced or told twice:

- a row and its notices commit together, so a failed notice is retried with
  its row, and a stored row is never notified twice;
- the turns told have their streams woken once that commits, and no others;
- a chat's cursor starts when it joins, so its first incident is told, and a
  Fork is not told what happened before it joined;
- the cursor moves when the prompt was dispatched (``turn_started``), not
  when the container started, so a turn that failed before its prompt went
  out tells the same incidents again.
"""

from __future__ import annotations

import json

import pytest
from tests.support.admin_sandboxes import member, seed
from tests.support.agent_jobs import create_job as _create_job
from tests.support.attempt_ledger import seed_attempt as _seed_attempt
from tests.support.change_wakes import RecordedWakes

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.notices import Notice, sandbox_incident
from cloud_agent.storage._sql.event_batches import append_attempt_events
from cloud_agent.storage.repositories import sandbox_incidents as repository
from cloud_agent.storage.repositories.sandbox_incidents import PostgresSandboxIncidentRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

SANDBOX = "asbx_incidents"
KINDS = ["out_of_memory", "browser_crashed", "mcp_server_failed"]
OOM_NOTICE = sandbox_incident("out_of_memory")


def _row(
    incident_id: str,
    kind: str,
    *,
    thread_id: str | None = None,
    notice: Notice | None = None,
    **details,
):
    row = {
        "event_type": f"incident.{kind}",
        "details": {
            "incident_id": incident_id,
            "scope": "member" if thread_id else "sandbox",
            "observed_at": "2026-11-05T10:00:00+00:00",
            "count": 1,
            **({"thread_id": thread_id} if thread_id else {}),
            **details,
        },
    }
    if notice is not None:
        row["notice"] = {"notice": notice, "thread_id": thread_id}
    return row


async def _group(db, store):
    """A sandbox with one member whose turn is running."""
    origin, attempt_id = await _seed_attempt(db, store, job=await seed(db, store, SANDBOX))
    await member(db, SANDBOX, origin, 0, attempt=attempt_id)
    return origin, attempt_id


async def _join(db, store, slot: int):
    """Another chat joins the sandbox with a running turn of its own."""
    job, attempt_id = await _seed_attempt(db, store, job=await _create_job(store))
    await member(db, SANDBOX, job, slot, attempt=attempt_id)
    return job, attempt_id


async def _lifecycle(db, attempt_id: int, phase: str, lease_generation: int = 1) -> None:
    async with db.acquire() as conn, conn.transaction():
        stored = await append_attempt_events(
            conn,
            attempt_id=attempt_id,
            lease_generation=lease_generation,
            events=(ReportedEvent("lifecycle", {"phase": phase}, None),),
        )
    assert stored is not None


async def _notices(db, attempt_id: int) -> list[Notice]:
    """The incidents that a turn's log tells, oldest first."""
    async with db.acquire() as conn:
        rows = await conn.fetch(
            "SELECT r.value->'data' AS data FROM agent_spans s "
            "JOIN agent_records r ON r.attempt_id = s.attempt_id AND r.seq = s.opened "
            "WHERE s.attempt_id = $1 AND s.name = 'sandbox_incident' ORDER BY s.opened",
            attempt_id,
        )
    return [Notice(name="sandbox_incident", data=json.loads(row["data"])) for row in rows]


async def _record(incidents, *rows):
    return await incidents.record_sandbox_incidents(
        host="runner-one", sandbox_id=SANDBOX, generation=1, incidents=list(rows)
    )


async def _untold(incidents, thread: str) -> list[str]:
    untold = await incidents.untold_incidents(thread_id=thread, kinds=KINDS, limit=10)
    return [] if untold is None else [row["details"]["incident_id"] for row in untold["rows"]]


async def _tell(db, incidents, thread: str, attempt_id: int, *, lease_generation: int = 1):
    """A claim builds its prompt and the prompt goes out."""
    untold = await incidents.untold_incidents(thread_id=thread, kinds=KINDS, limit=10)
    if untold is not None:
        await incidents.mark_attempt_incidents(
            attempt_id=attempt_id, thread_id=thread, through_id=untold["through_id"]
        )
    await _lifecycle(db, attempt_id, "started", lease_generation)
    await _lifecycle(db, attempt_id, "turn_started", lease_generation)


async def test_a_row_is_stored_once_and_only_for_the_host_holding_the_sandbox(
    ledger_db, ledger_store
):
    await _group(ledger_db, ledger_store)
    incidents = PostgresSandboxIncidentRepository(ledger_db, RecordedWakes())
    rows = [_row("docker:a:1:oom", "out_of_memory"), _row("journal:a:j:1", "browser_crashed")]

    assert (
        await incidents.record_sandbox_incidents(
            host="someone-else", sandbox_id=SANDBOX, generation=1, incidents=rows
        )
        == []
    )
    stored = await _record(incidents, *rows)
    assert [row["event_type"] for row in stored] == [
        "incident.out_of_memory",
        "incident.browser_crashed",
    ]
    # A beat sent again stores nothing new: the host had not heard the answer.
    assert await _record(incidents, *rows) == []
    async with ledger_db.acquire() as conn:
        source = await conn.fetch(
            "SELECT source FROM agent_sandbox_events WHERE starts_with(event_type, 'incident.')"
        )
    assert [row["source"] for row in source] == ["host", "host"]


async def test_a_notice_lands_in_the_running_turns_it_concerns_once(ledger_db, ledger_store):
    _, attempt_id = await _group(ledger_db, ledger_store)
    sibling, sibling_attempt = await _join(ledger_db, ledger_store, 1)
    mcp = sandbox_incident("mcp_server_failed", alias="docs")
    incidents = PostgresSandboxIncidentRepository(ledger_db, RecordedWakes())

    await _record(
        incidents,
        _row("oom", "out_of_memory", notice=OOM_NOTICE),
        _row("mcp", "mcp_server_failed", thread_id=sibling["thread_id"], notice=mcp),
        _row("peak", "memory_high", peak=9, limit=10),
    )
    await _record(incidents, _row("oom", "out_of_memory", notice=OOM_NOTICE))  # a replay

    assert await _notices(ledger_db, attempt_id) == [OOM_NOTICE]
    assert await _notices(ledger_db, sibling_attempt) == [OOM_NOTICE, mcp]


async def test_a_notice_that_fails_rolls_its_row_back_and_the_retry_delivers_it(
    ledger_db, ledger_store, monkeypatch
):
    """Review P2: the row committed, its notice did not, and the retry was a no-op."""
    _, attempt_id = await _group(ledger_db, ledger_store)
    _, sibling_attempt = await _join(ledger_db, ledger_store, 1)
    incidents = PostgresSandboxIncidentRepository(ledger_db, RecordedWakes())
    real = repository.add_notice
    calls: list[int] = []

    async def second_turn_fails(conn, *, attempt_id, **kwargs):
        calls.append(attempt_id)
        if len(calls) == 2:
            raise RuntimeError("the second turn could not be told")
        return await real(conn, attempt_id=attempt_id, **kwargs)

    monkeypatch.setattr(repository, "add_notice", second_turn_fails)
    with pytest.raises(RuntimeError):
        await _record(incidents, _row("oom", "out_of_memory", notice=OOM_NOTICE))
    # Nothing committed: neither the row nor the first turn's notice.
    assert (
        await _notices(ledger_db, attempt_id) == []
        and await _notices(ledger_db, sibling_attempt) == []
    )
    assert await _untold(incidents, "no-such-thread") == []

    monkeypatch.setattr(repository, "add_notice", real)
    assert [
        row["event_type"]
        for row in await _record(incidents, _row("oom", "out_of_memory", notice=OOM_NOTICE))
    ] == ["incident.out_of_memory"]
    await _record(incidents, _row("oom", "out_of_memory", notice=OOM_NOTICE))
    assert await _notices(ledger_db, attempt_id) == [OOM_NOTICE]
    assert await _notices(ledger_db, sibling_attempt) == [OOM_NOTICE]


async def test_the_turns_told_have_their_streams_woken_once_it_commits(
    ledger_db, ledger_store, monkeypatch
):
    """A notice is an event in a running turn: its job's streams read it after the commit."""
    origin, attempt_id = await _group(ledger_db, ledger_store)
    _, sibling_attempt = await _join(ledger_db, ledger_store, 1)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 minute' WHERE id = $1",
            sibling_attempt,
        )
    wakes = RecordedWakes()
    incidents = PostgresSandboxIncidentRepository(ledger_db, wakes)

    await _record(incidents, _row("peak", "memory_high", peak=9, limit=10))
    assert wakes.job_events == [], "a row nobody is shown tells no turn"

    await _record(incidents, _row("oom", "out_of_memory", notice=OOM_NOTICE))
    assert await _notices(ledger_db, attempt_id) == [OOM_NOTICE]
    assert await _notices(ledger_db, sibling_attempt) == []
    assert wakes.job_events == [origin["id"]], "the sibling's lease lapsed: not told, not woken"
    assert wakes.owner_changes == [], "a notice carries no usage"

    wakes.clear()

    async def telling_fails(conn, **kwargs):
        raise RuntimeError("the turn could not be told")

    monkeypatch.setattr(repository, "add_notice", telling_fails)
    with pytest.raises(RuntimeError):
        await _record(incidents, _row("oom-2", "out_of_memory", notice=OOM_NOTICE))
    assert wakes.job_events == [], "nothing committed, nobody woken"


async def test_a_chats_first_incident_is_told_even_when_its_first_turn_had_none(
    ledger_db, ledger_store
):
    """Review P1: no incident at the first claim left no cursor, and the first one was skipped."""
    origin, attempt_id = await _group(ledger_db, ledger_store)
    thread = origin["thread_id"]
    incidents = PostgresSandboxIncidentRepository(ledger_db, RecordedWakes())
    await _tell(ledger_db, incidents, thread, attempt_id)  # the first turn: nothing to tell

    await _record(incidents, _row("crash", "browser_crashed"))
    assert await _untold(incidents, thread) == ["crash"]


async def test_a_fork_is_told_only_what_happened_after_it_joined(ledger_db, ledger_store):
    origin, _ = await _group(ledger_db, ledger_store)
    incidents = PostgresSandboxIncidentRepository(ledger_db, RecordedWakes())
    await _record(incidents, _row("before", "out_of_memory"))

    fork, _ = await _join(ledger_db, ledger_store, 1)
    assert await _untold(incidents, fork["thread_id"]) == []
    await _record(incidents, _row("after", "browser_crashed"))
    assert await _untold(incidents, fork["thread_id"]) == ["after"]
    # The chat that was there all along hears both.
    assert await _untold(incidents, origin["thread_id"]) == ["after", "before"]


async def test_the_cursor_moves_when_the_prompt_goes_out_not_when_the_container_starts(
    ledger_db, ledger_store
):
    """Review P2: ``started`` comes before the workspace, uploads and runtime checks."""
    origin, attempt_id = await _group(ledger_db, ledger_store)
    thread = origin["thread_id"]
    incidents = PostgresSandboxIncidentRepository(ledger_db, RecordedWakes())
    await _record(incidents, _row("a", "out_of_memory"))

    untold = await incidents.untold_incidents(thread_id=thread, kinds=KINDS, limit=10)
    assert untold is not None and [row["details"]["incident_id"] for row in untold["rows"]] == ["a"]
    await incidents.mark_attempt_incidents(
        attempt_id=attempt_id, thread_id=thread, through_id=untold["through_id"]
    )
    await _lifecycle(ledger_db, attempt_id, "started")
    # The container started; the turn then failed before its prompt went out.
    assert await _untold(incidents, thread) == ["a"]

    _, retry_id = await _seed_attempt(ledger_db, ledger_store, job=origin, attempt_no=2)
    await _tell(ledger_db, incidents, thread, retry_id, lease_generation=2)
    assert await _untold(incidents, thread) == []


async def test_only_the_chats_own_and_the_sandboxs_incidents_are_told(ledger_db, ledger_store):
    origin, attempt_id = await _group(ledger_db, ledger_store)
    thread = origin["thread_id"]
    sibling, _ = await _join(ledger_db, ledger_store, 1)
    incidents = PostgresSandboxIncidentRepository(ledger_db, RecordedWakes())
    await _record(
        incidents,
        _row("b", "browser_crashed"),
        _row("c", "mcp_server_failed", thread_id=thread, alias="docs", phase="start"),
        _row("d", "mcp_server_failed", thread_id=sibling["thread_id"], alias="x", phase="start"),
        _row("e", "memory_high", peak=9, limit=10),
    )
    untold = await incidents.untold_incidents(thread_id=thread, kinds=KINDS, limit=10)
    assert untold is not None
    # Its own failure and the sandbox's; not a sibling's, not a peak.
    assert [row["details"]["incident_id"] for row in untold["rows"]] == ["c", "b"]
    assert untold["total"] == 2
    await _tell(ledger_db, incidents, thread, attempt_id)
    assert await _untold(incidents, thread) == []
    assert await _untold(incidents, sibling["thread_id"]) == ["d", "b"]


async def test_a_membership_without_a_cursor_starts_one_explicitly(ledger_db, ledger_store):
    origin, _ = await _group(ledger_db, ledger_store)
    thread = origin["thread_id"]
    incidents = PostgresSandboxIncidentRepository(ledger_db, RecordedWakes())
    await _record(incidents, _row("old", "out_of_memory"))
    async with ledger_db.acquire() as conn:
        await conn.execute("DELETE FROM agent_thread_incident_cursors WHERE thread_id = $1", thread)

    assert await incidents.untold_incidents(thread_id=thread, kinds=KINDS, limit=10) is None
    await _record(incidents, _row("new", "browser_crashed"))
    assert await _untold(incidents, thread) == ["new"]


async def _checkpoint(db, checkpoint_id: str, captured_at: str) -> None:
    async with db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_sandbox_checkpoints (
                id, sandbox_id, generation, host, container_id, base_image, runtime_id,
                object_key, sha256, size_bytes, new_layer_bytes, layer_count, format_version,
                captured_at
            ) VALUES ($1, $2, 1, 'runner-one', 'container', 'image', 'claude-code',
                      'key', repeat('a', 64), 1, 1, 1, 1, $3::text::timestamptz)
            """,
            checkpoint_id * 32,
            SANDBOX,
            captured_at,
        )


@pytest.mark.parametrize(
    "kind",
    [
        "archive_too_large",
        "checkpoint_too_large",
        "checkpoint_no_space.repeated",
        "checkpoint_failed",
    ],
)
async def test_only_a_later_checkpoint_ends_an_incident_of_a_stop_that_was_not_saved(
    ledger_db, ledger_store, kind: str
):
    origin, _ = await _group(ledger_db, ledger_store)
    incidents = PostgresSandboxIncidentRepository(ledger_db, RecordedWakes())
    await _record(incidents, _row("oom", "out_of_memory"), _row("unsaved", kind, limit=10))

    async def standing() -> tuple[list[str], str | None]:
        untold = await incidents.untold_incidents(
            thread_id=origin["thread_id"], kinds=[kind, "out_of_memory"], limit=10
        )
        assert untold is not None and untold["total"] == len(untold["rows"])
        listed = await ledger_store.admin_sandboxes.list_sandboxes(
            cursor=None, limit=10, state="all"
        )
        return [row["details"]["incident_id"] for row in untold["rows"]], listed.sandboxes[
            0
        ].last_incident

    # Of the run before, which the stop at 10:00 ended.
    await _checkpoint(ledger_db, "a", "2026-11-05T09:59:00+00:00")
    assert await standing() == (["unsaved", "oom"], kind)

    await _checkpoint(ledger_db, "b", "2026-11-05T10:01:00+00:00")
    assert await standing() == (["oom"], "out_of_memory")


async def test_a_claims_notice_lands_in_its_own_turn_while_it_holds_the_lease(
    ledger_db, ledger_store
):
    origin, attempt_id = await _group(ledger_db, ledger_store)
    _, sibling_attempt = await _join(ledger_db, ledger_store, 1)
    wakes = RecordedWakes()
    incidents = PostgresSandboxIncidentRepository(ledger_db, wakes)
    notice = sandbox_incident("checkpoint_too_large")

    for lease_generation in (1, 2):  # the second is not its lease
        await incidents.show_in_attempt(
            attempt_id=attempt_id,
            lease_generation=lease_generation,
            notice=notice,
        )

    assert await _notices(ledger_db, attempt_id) == [notice]
    assert await _notices(ledger_db, sibling_attempt) == []
    assert wakes.job_events == [origin["id"]]
