"""How turns start, summed up and listed from the stages that were stored of them."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import create_job
from tests.support.attempt_ledger import seed_attempt

from cloud_agent.domain.cursors import cursor_scope, decode_cursor
from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.startups import StartupWindowTooWide
from cloud_agent.schemas.admin_startups import (
    StartupCursor,
    StartupFilters,
    StartupListFilters,
)
from cloud_agent.storage._sql.trajectory import append_records
from cloud_agent.storage.repositories.admin import startups
from cloud_agent_shared.trajectory.events.reader import EventReader

if TYPE_CHECKING:
    from cloud_agent.schemas.admin_startups import (
        AdminStartup,
        AdminStartupList,
        AdminStartupSummary,
    )
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)
DAY = timedelta(days=1)
#: The first turn of a new chat, as a runner tells of its startup.
FIRST_TURN = (
    Path(__file__).parents[2] / "fixtures/trajectory_events/claude-code_startup_stages.json"
)

BEGAN = {"began": "startup"}
FACTS = {
    "startup_path": "new_group",
    "container_action": "create",
    "resident_action": "new",
    "workspace_action": "prepare",
}


def _ended(state: str = "done", path: str | None = "new_group") -> dict[str, Any]:
    """The end of a startup, whose path is known once the agent's process is there."""
    how = {} if state == "done" else {"state": state}
    return {"ended": "startup", **how, "facts": FACTS | {"startup_path": path} if path else {}}


class _Turns:
    """Attempts with the stages that their runner told of."""

    def __init__(self, pool: Any, store: Storage) -> None:
        self.pool = pool
        self.store = store

    async def attempt(
        self,
        *told: tuple[int, dict[str, Any]],
        status: str = "finished",
        started_at: datetime = NOON,
        job: dict[str, Any] | None = None,
        no: int = 1,
        **columns: str,
    ) -> int:
        """An attempt that told each event so many milliseconds after it began."""
        _, attempt_id = await seed_attempt(
            self.pool,
            self.store,
            job=job,
            attempt_no=no,
            started_at=started_at,
            finished_at=None if status == "running" else started_at + DAY / 24,
        )
        for name, value in {"status": status, **columns}.items():
            await self.pool.execute(
                f"UPDATE agent_attempts SET {name} = $2 WHERE id = $1", attempt_id, value
            )
        await self.tell(
            attempt_id,
            *(
                ReportedEvent("stage", payload, seq, started_at + timedelta(milliseconds=ms))
                for seq, (ms, payload) in enumerate(told, 1)
            ),
        )
        return attempt_id

    async def server(self, host: str, **labels: str) -> None:
        await self.pool.execute(
            "INSERT INTO agent_runner_hosts (host, labels) VALUES ($1, $2::jsonb)",
            host,
            json.dumps(labels),
        )

    async def tell(self, attempt_id: int, *events: ReportedEvent) -> None:
        reader = EventReader("claude-code")
        for event in events:
            reader.read(event)
        async with self.pool.acquire() as conn, conn.transaction():
            await append_records(conn, attempt_id, reader.take())

    async def summary(
        self, since: datetime = NOON - DAY, until: datetime = NOON + DAY, **filters: str
    ) -> AdminStartupSummary:
        return await self.store.admin_startups.summary(
            filters=StartupFilters(**filters), since=since, until=until
        )

    async def page(
        self,
        since: datetime | None = NOON - DAY,
        cursor: StartupCursor | None = None,
        limit: int = 50,
        **filters: Any,
    ) -> AdminStartupList:
        return await self.store.admin_startups.list_startups(
            filters=StartupListFilters(**filters),
            since=since,
            until=NOON + DAY,
            cursor=cursor,
            limit=limit,
        )

    async def listed(self, **asked: Any) -> list[AdminStartup]:
        page = await self.page(**asked)
        assert page.next_cursor is None
        return page.startups


@pytest.fixture
def turns(job_pool, job_store: Storage) -> _Turns:
    return _Turns(job_pool, job_store)


async def test_each_startup_stands_as_it_ended_and_only_those_that_are_done_have_a_length(
    turns: _Turns,
) -> None:
    ran = {
        "done": [await turns.attempt((0, BEGAN), (ms, _ended())) for ms in (100, 200, 900)],
        "failed": [await turns.attempt((0, BEGAN), (5_000, _ended("failed", None)))],
        "stopped": [await turns.attempt((0, BEGAN), (1, _ended("stopped", None)))],
        "lost": [
            await turns.attempt((0, BEGAN), status="superseded"),
            await turns.attempt((0, BEGAN), status="aborted"),
            # Its runner went on, but its end was never told.
            await turns.attempt((0, BEGAN), status="finished"),
        ],
        "open": [await turns.attempt((0, BEGAN), status="running")],
    }

    summary = await turns.summary()

    total = summary.startups
    assert {state: getattr(total, state) for state in ran} == {
        state: len(attempts) for state, attempts in ran.items()
    }
    assert total.count == summary.attempts == 9
    assert (total.p50_ms, total.p95_ms) == (200, pytest.approx(830))
    assert (total.min_ms, total.max_ms) == (100, 900)
    everything = {row.attempt_id: row for row in await turns.listed()}
    for state, attempts in ran.items():
        assert {everything.pop(attempt_id).state for attempt_id in attempts} == {state}
        listed = await turns.listed(state=state)
        assert {row.attempt_id for row in listed} == set(attempts)
    assert everything == {}


async def test_an_attempt_whose_process_never_started_is_counted_from_its_row(
    turns: _Turns,
) -> None:
    await turns.server("runner-two")
    await turns.attempt((0, BEGAN), (100, _ended()))
    await turns.attempt(status="aborted", host_id="runner-two")
    await turns.attempt(status="superseded")
    # Its host is from a release that tells of no stages, or has told of none yet.
    await turns.attempt(status="finished")
    await turns.attempt(status="running")

    summary = await turns.summary()

    assert (summary.attempts, summary.never_started, summary.startups.count) == (5, 2, 1)
    assert [group.count for group in summary.groups] == [1]
    assert (await turns.summary(host="runner-two")).never_started == 1
    assert len(await turns.listed()) == 1


async def test_every_attempt_of_a_turn_is_a_startup_of_its_own(turns: _Turns) -> None:
    job = await create_job(turns.store)
    lost = await turns.attempt((0, BEGAN), status="superseded", job=job, no=1)
    await turns.attempt(status="aborted", job=job, no=2, started_at=NOON + DAY / 24)
    done = await turns.attempt(
        (0, BEGAN), (70, _ended()), job=job, no=3, started_at=NOON + DAY / 12
    )
    await turns.attempt((0, BEGAN), (10, _ended()))

    summary = await turns.summary()

    assert (summary.startups.count, summary.never_started) == (3, 1)
    for named in ({"job_id": job["id"]}, {"thread_id": job["thread_id"]}):
        rows = await turns.listed(since=None, **named)
        assert [(row.attempt_id, row.attempt_no, row.state) for row in rows] == [
            (done, 3, "done"),
            (lost, 1, "lost"),
        ]
        assert {(row.job_id, row.turn_no, row.thread_id) for row in rows} == {
            (job["id"], job["turn_no"], job["thread_id"])
        }
    [one] = await turns.listed(since=None, attempt_id=lost)
    assert (one.attempt_id, one.duration_ms, one.path) == (lost, None, None)


async def test_a_row_says_where_and_how_the_turn_started(turns: _Turns) -> None:
    await turns.server("runner-one", physical_host="Server one")
    await turns.attempt(
        (0, BEGAN), (1_234, _ended()), host_id="runner-one", runtime_version="2.0.1"
    )

    [row] = await turns.listed()

    assert row.model_dump(include=set(FACTS) - {"startup_path"}) == {
        name: fact for name, fact in FACTS.items() if name != "startup_path"
    }
    assert (row.path, row.host, row.physical_host) == ("new_group", "runner-one", "Server one")
    assert (row.runtime, row.runtime_version) == ("claude-code", "2.0.1")
    assert (row.started_at, row.duration_ms, row.state) == (NOON, 1_234, "done")


async def test_the_stages_are_told_apart_by_who_ran_them_and_never_added_up(
    turns: _Turns,
) -> None:
    turn = json.loads(FIRST_TURN.read_text())
    attempt_id = await turns.attempt()
    await turns.tell(
        attempt_id,
        *(
            ReportedEvent(
                event["event_type"], event["payload"], seq, datetime.fromisoformat(event["at"])
            )
            for seq, event in enumerate(turn["events"], 1)
        ),
    )

    summary = await turns.summary()

    stages = {(stage.within, stage.name): stage for stage in summary.stages}
    assert len(stages) == len(summary.stages)
    clone = stages[None, "clone"]
    assert (clone.part, clone.count, clone.p50_ms) == ("runner", 1, 1199)
    assert stages["supervisor_acquire", "container_create"].part == "sandbox_manager"
    # A read inside the sync that made it is still the sandbox manager's.
    assert stages["supervisor_acquire", "guest_network_read"].part == "sandbox_manager"
    assert (None, "startup") not in stages
    # The clone went on beside the others, so together they are longer than the startup.
    assert summary.startups.max_ms is not None
    alone = [stage.p50_ms or 0 for stage in summary.stages if stage.within is None]
    assert sum(alone) > summary.startups.max_ms
    order = [stage.name for stage in summary.stages if stage.within is None]
    assert order[:4] == ["claim", "preflight", "reserve", "supervisor_acquire"]
    around = [stage.within or stage.name for stage in summary.stages]
    assert [name for n, name in enumerate(around) if name != around[n - 1]] == order


async def test_the_steps_of_the_runner_inside_its_own_stage_stay_the_runners(
    turns: _Turns,
) -> None:
    def ran(name: str, ms: int, state: str = "done") -> dict[str, Any]:
        began = (NOON + timedelta(milliseconds=5)).isoformat()
        return {"name": name, "started_at": began, "duration_ms": ms} | (
            {} if state == "done" else {"state": state}
        )

    def startup(ms: int, state: str) -> tuple[tuple[int, dict[str, Any]], ...]:
        return (
            (0, BEGAN),
            (0, {"began": "checkout"}),
            (90, {"within": "checkout", "stages": [ran("source_wait", ms, state)]}),
            (100, {"ended": "checkout", "began": "resident_start"}),
            (190, {"within": "resident_start", "stages": [ran("a_newer_step", ms)]}),
            (200, {"ended": "resident_start", "began": "a_newer_stage"}),
            (300, _ended()),
        )

    await turns.attempt(*startup(10, "done"))
    await turns.attempt(*startup(30, "done"))
    await turns.attempt(*startup(80, "failed"))

    stages = (await turns.summary()).stages

    assert [
        (stage.within, stage.name, stage.part, stage.count, stage.failed) for stage in stages
    ] == [
        (None, "checkout", "runner", 3, 0),
        ("checkout", "source_wait", "runner", 3, 1),
        (None, "resident_start", "runner", 3, 0),
        # Of a newer host: its name is not known here, but whose it is and how long it took are.
        ("resident_start", None, "sandbox_manager", 3, 0),
        (None, None, "runner", 3, 0),
    ]
    wait, newer = stages[1], stages[3]
    assert (wait.p50_ms, wait.p95_ms) == (20, 29)
    assert (newer.p50_ms, newer.p95_ms) == (30, 75)


async def test_nothing_is_counted_from_before_stages_were_recorded(turns: _Turns) -> None:
    early = NOON - 3 * DAY
    assert (await turns.summary(since=early)).recorded_since is None
    await turns.attempt(status="finished", started_at=early)
    await turns.attempt(status="aborted", started_at=early)
    nothing = await turns.summary(since=early)
    assert (nothing.recorded_since, nothing.attempts, nothing.never_started) == (None, 0, 0)
    assert (nothing.startups.count, nothing.startups.p50_ms, nothing.stages) == (0, None, [])

    await turns.attempt((0, BEGAN), (40, _ended()), started_at=NOON)
    await turns.attempt(status="aborted", started_at=NOON + DAY / 24)

    summary = await turns.summary(since=early - DAY)
    assert (summary.since, summary.recorded_since) == (early - DAY, NOON)
    assert (summary.attempts, summary.startups.count, summary.never_started) == (2, 1, 1)
    # A window that ends before then has nothing in it, and still says since when there is.
    before = await turns.summary(since=early, until=early + DAY)
    assert (before.recorded_since, before.attempts) == (NOON, 0)


async def test_a_group_and_the_list_that_its_values_select_are_the_same_startups(
    turns: _Turns,
) -> None:
    codex = await create_job(turns.store, runtime="codex")
    kinds: list[tuple[dict[str, Any], int]] = [
        ({"runtime_version": "2.0.1"}, 3),
        ({"runtime_version": "2.0.2"}, 2),
        ({}, 1),
        ({"job": codex, "runtime_version": "2.0.1"}, 1),
    ]
    for columns, times in kinds:
        for _ in range(times):
            await turns.attempt((0, BEGAN), (50, _ended()), **columns)
    await turns.attempt((0, BEGAN), (9, _ended("failed", None)), runtime_version="2.0.1")

    groups = (await turns.summary()).groups

    assert [
        (group.runtime, group.runtime_version, group.path, group.count, group.failed)
        for group in groups
    ] == [
        ("claude-code", "2.0.1", "new_group", 3, 0),
        ("claude-code", "2.0.2", "new_group", 2, 0),
        ("claude-code", "2.0.1", None, 1, 1),
        ("claude-code", None, "new_group", 1, 0),
        ("codex", "2.0.1", "new_group", 1, 0),
    ]
    for group in groups:
        filters = {
            "runtime": group.runtime,
            "runtime_version": group.runtime_version or "unknown",
            "execution_profile": group.execution_profile,
            "path": group.path or "unknown",
        }
        assert len(await turns.listed(**filters)) == group.count
        alone = await turns.summary(**filters)
        assert alone.groups == [group]
        assert (alone.startups.count, alone.startups.p50_ms) == (group.count, group.p50_ms)
        # The window's own figure stays, so that what a filter leaves out can be seen.
        assert alone.attempts == 8


async def _pages(turns: _Turns, limit: int, **filters: Any) -> list[list[int]]:
    scope = cursor_scope(StartupListFilters(**filters).model_dump())
    pages: list[list[int]] = []
    cursor = None
    while cursor is not None or not pages:
        page = await turns.page(cursor=cursor, limit=limit, **filters)
        pages.append([row.attempt_id for row in page.startups])
        cursor = decode_cursor(page.next_cursor, StartupCursor, scope)
    return pages


async def test_pages_hold_every_startup_once_newest_first(turns: _Turns) -> None:
    """Also those of one moment, and also when an attempt's spans are written anew between pages."""
    ran = [
        await turns.attempt((0, BEGAN), (50, _ended()), started_at=NOON + n // 3 * DAY / 24)
        for n in range(8)
    ]
    assert await _pages(turns, 3) == [ran[:-4:-1], ran[-4:-7:-1], ran[-7::-1]]

    first = await turns.page(limit=3)
    await turns.pool.execute("DELETE FROM agent_spans")
    for attempt_id in ran:
        await turns.pool.execute(
            """INSERT INTO agent_spans
                   (attempt_id, no, kind, name, parent, state, clock, facts, opened, ended)
               VALUES ($1, 1, 'stage', 'startup', 0, 'done', 'read', '{}', 1, 2)""",
            attempt_id,
        )
    scope = cursor_scope(StartupListFilters().model_dump())
    cursor = decode_cursor(first.next_cursor, StartupCursor, scope)
    second = await turns.page(limit=3, cursor=cursor)
    assert [row.attempt_id for row in second.startups] == ran[-4:-7:-1]


async def test_a_page_that_looked_far_enough_goes_on_from_there(turns: _Turns, monkeypatch) -> None:
    """So a filter that few startups pass is answered soon, if with an empty page."""
    monkeypatch.setattr(startups, "MAX_ATTEMPTS_WALKED", 3)
    ran = [
        await turns.attempt(
            (0, BEGAN),
            (50, _ended("failed" if n in (0, 1, 7) else "done")),
            started_at=NOON + n * DAY / 24,
        )
        for n in range(8)
    ]
    assert await _pages(turns, 50, state="failed") == [[ran[7]], [], [ran[1], ran[0]]]
    assert [number for page in await _pages(turns, 2) for number in page] == ran[::-1]


async def test_the_stages_of_very_many_startups_are_those_of_some_of_them(
    turns: _Turns, monkeypatch
) -> None:
    ran = [
        await turns.attempt((0, BEGAN), (0, {"began": "checkout"}), (50, _ended()), started_at=NOON)
        for _ in range(20)
    ]
    every = await turns.summary()
    assert (every.stages_one_in, every.stages[0].count) == (1, 20)
    monkeypatch.setattr(startups, "MAX_STARTUPS_READ", 5)

    some = await turns.summary()

    assert some.stages_one_in == 4
    [checkout] = some.stages
    assert checkout.count == len(startups._one_in(4, ran)) < 20
    # The counts an administrator reads as counts stay those of every startup.
    assert (some.startups, some.groups) == (every.startups, every.groups)


async def test_a_summary_that_takes_too_long_says_so(turns: _Turns, monkeypatch) -> None:
    await turns.attempt((0, BEGAN), (50, _ended()))
    read_view = startups.read_view

    @asynccontextmanager
    async def impatient(pool):
        async with read_view(pool) as conn:
            await conn.execute("SET LOCAL statement_timeout = '50ms'")
            yield conn

    monkeypatch.setattr(startups, "read_view", impatient)
    monkeypatch.setattr(
        startups, "_FIGURES_SQL", f"SELECT pg_sleep(5) FROM ({startups._FIGURES_SQL}) AS figures"
    )
    with pytest.raises(StartupWindowTooWide):
        await turns.summary()
