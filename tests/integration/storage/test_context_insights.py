"""An owner's conversations compared by what their requests carried: which count, in what order.

``test_random_conversations.py`` holds the figures of a conversation to its Context view.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from itertools import combinations
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from tests.support.conversations import (
    BASE,
    BULK_OUTPUT_TOKENS,
    OTHER,
    OWNER,
    add_attempt,
    add_thread,
    add_turn,
    asked,
    bulk_history,
    conversation,
    done,
    ranking,
)
from tests.support.owners import SESSIONS, use_session_secret

from cloud_agent.api import context as context_api, owner_usage as owner_usage_api
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.domain.projects import resolve_project_repositories
from cloud_agent.storage.repositories.context_insights import PostgresContextInsights
from cloud_agent_shared.trajectory.records import Note

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]
DAY = timedelta(days=1)
#: The first moment of the day of ``BASE``.
MIDNIGHT = BASE.replace(hour=0)


def _threads(ranked) -> list[str]:
    return [each.thread_id for each in ranked.conversations]


async def test_a_conversation_is_ranked_by_what_its_turns_in_the_range_did(
    ledger_db, ledger_store
) -> None:
    compacted = done(3, "event", name="compact_boundary")
    for hour, (name, records) in enumerate(
        {
            "largest": [asked(1, 900)],
            "busiest": [asked(1, 100), asked(2, 200), asked(4, 300)],
            "compacted": [asked(1, 100), asked(2, 800), compacted],
            "unsized": [asked(1), done(2, "event", name="compact_boundary")],
            "silent": [asked(1)],
        }.items()
    ):
        at = BASE + timedelta(hours=hour)
        await conversation(ledger_db, ledger_store, [records], thread_id=name, at=at)
    # What it did before the range does not count, and neither does another owner's.
    before = BASE - 9 * DAY
    old = await add_turn(ledger_db, ledger_store, "largest", 2, created_at=before)
    await add_attempt(ledger_db, old, [asked(1, 5000), compacted, done(4, "event")])
    await conversation(
        ledger_db, ledger_store, [[asked(1, 9000)]], thread_id="stranger", user_id=OTHER
    )
    expected = {
        "recent": ["silent", "unsized", "compacted", "busiest", "largest"],
        "peak": ["largest", "compacted", "busiest", "silent", "unsized"],
        "compactions": ["unsized", "compacted", "silent", "busiest", "largest"],
        "requests": ["busiest", "compacted", "silent", "unsized", "largest"],
    }
    for sort, threads in expected.items():
        assert _threads(await ranking(ledger_store, sort=sort)) == threads, sort
    ranked = await ranking(ledger_store)
    # A size that nobody reported is unknown and not 0.
    assert {each.thread_id: each.peak_prompt_tokens for each in ranked.conversations} == {
        "largest": 900,
        "busiest": 300,
        "compacted": 800,
        "unsized": None,
        "silent": None,
    }
    summary = ranked.summary
    # Nothing was told of the context of one of them.
    assert (summary.conversations, summary.conversations_observed, summary.turns) == (5, 4, 5)
    assert (summary.main_requests, summary.compactions, summary.peak_prompt_tokens) == (8, 2, 900)


async def test_pages_go_on_through_conversations_that_are_alike(ledger_db, ledger_store) -> None:
    names = [f"athr_{name}" for name in "dbeac"]
    for name in names:
        await conversation(ledger_db, ledger_store, [[asked(1, 500)]], thread_id=name)
    for sort in ("recent", "peak", "compactions", "requests"):
        pages = [await ranking(ledger_store, sort=sort, limit=2)]
        while pages[-1].following is not None:
            after = pages[-1].following
            pages.append(await ranking(ledger_store, sort=sort, limit=2, after=after))
        assert [_threads(page) for page in pages] == [
            ["athr_e", "athr_d"],
            ["athr_c", "athr_b"],
            ["athr_a"],
        ]
        # Every page has the sums of the whole range, and the first what is drawn once.
        assert {page.summary.conversations for page in pages} == {5}
        for part in ("activity", "projects", "composition"):
            assert [getattr(page, part) is not None for page in pages] == [True, False, False]
        assert all(each.composition for page in pages for each in page.conversations)
    assert (await ranking(ledger_store, limit=5)).following is None


async def _project(store, name: str) -> str:
    made = await store.projects.create_named_project(
        user_id=OWNER, name=name, repositories=resolve_project_repositories([("acme/web", None)])
    )
    return made["id"]


async def test_a_filter_leaves_only_the_conversations_it_names(ledger_db, ledger_store) -> None:
    checkout, closed = [await _project(ledger_store, name) for name in ("Checkout", "Closed")]
    for number, (name, columns) in enumerate(
        {
            "web": {"title": "Fix the Login", "repo": "acme/web"},
            "api": {"title": "100% covered", "repo": "acme/api"},
            "scratch": {"title": "Try it", "repo": None},
            "named": {"title": "Pay", "repo": None, "project_id": checkout},
            "kept": {"title": "Pay later", "repo": None, "project_id": closed},
        }.items()
    ):
        records = [asked(1, 100), done(2, "text", output="x" * 4)]
        await conversation(
            ledger_db, ledger_store, [records], thread_id=name, at=BASE + number * DAY, **columns
        )
    # Its conversations are still its own.
    await ledger_store.projects.delete_named_project(user_id=OWNER, project_id=closed)

    async def listed(**filters: Any) -> set[str]:
        ranked = await ranking(ledger_store, until=BASE + 9 * DAY, **filters)
        names = set(_threads(ranked))
        # Everything beside the list is of the same conversations.
        assert ranked.summary.conversations == len(names)
        assert ranked.composition.recorded.turns == len(names)
        # But for the days, of which one is chosen, and the projects, likewise.
        if "day_since" not in filters:
            assert sum(day.conversations for day in ranked.activity) == len(names)
        if filters.keys() <= {"q", "day_since", "day_until"}:
            assert sum(project.conversations for project in ranked.projects) == len(names)
        return names

    assert await listed() == {"web", "api", "scratch", "named", "kept"}
    assert await listed(q="login") == {"web"}
    assert await listed(q="ACME") == {"web", "api"}
    # No character of a search stands for others.
    assert await listed(q="0%") == {"api"}
    assert await listed(q="_") == set()
    assert await listed(repo="acme/web") == {"web"}
    assert await listed(temporary=True) == {"scratch"}
    assert await listed(project_id=checkout) == {"named"}
    second = {"day_since": MIDNIGHT + DAY, "day_until": MIDNIGHT + 2 * DAY}
    assert await listed(**second) == {"api"}
    assert await listed(q="login", **second) == set()

    chosen = await ranking(ledger_store, until=BASE + 9 * DAY, project_id=closed, **second)
    assert not chosen.conversations
    assert [day.day for day in chosen.activity] == [(BASE + 4 * DAY).date()]
    assert [(project.repo, project.project_name) for project in chosen.projects] == [
        ("acme/api", None)
    ]
    projects = (await ranking(ledger_store, until=BASE + 9 * DAY)).projects
    assert {(each.repo, each.project_id, each.project_name) for each in projects} == {
        ("acme/web", None, None),
        ("acme/api", None, None),
        (None, None, None),
        (None, checkout, "Checkout"),
        (None, closed, "Closed"),
    }


async def test_a_turn_counts_on_the_day_it_was_asked(ledger_db, ledger_store) -> None:
    moment = timedelta(microseconds=1)
    await add_thread(ledger_db, ledger_store, "athr_edges")
    for turn_no, at in enumerate(
        [MIDNIGHT - moment, MIDNIGHT, MIDNIGHT + DAY - moment, MIDNIGHT + DAY], start=1
    ):
        job = await add_turn(ledger_db, ledger_store, "athr_edges", turn_no, created_at=at)
        # Each was over on the day after.
        subagents = [done(2, "tool", name="Task"), asked(3, 7, agent=2, parent=2)]
        await add_attempt(ledger_db, job, [asked(1, 100 * turn_no), *subagents], at=at + DAY)
    ranked = await ranking(ledger_store, since=MIDNIGHT, until=MIDNIGHT + DAY)
    [listed] = ranked.conversations
    assert (listed.turns, listed.peak_prompt_tokens) == (2, 300)
    # Its page opens at its newest turn, in the range or not.
    assert listed.latest_job_id == "athr_edges-j4"

    async with ledger_db.acquire() as conn:
        # The days are those of UTC, wherever the database server stands.
        await conn.execute("SET timezone = 'Asia/Shanghai'")
        store = SimpleNamespace(context_insights=PostgresContextInsights(_Watched(conn)))
        ranked = await ranking(store, since=MIDNIGHT - DAY, until=MIDNIGHT + 2 * DAY)
        await conn.execute("RESET timezone")
    # All input that was sent on a day, the subagents' too.
    assert [
        (day.day, day.turns, day.main_requests, day.prompt_tokens) for day in ranked.activity
    ] == [
        ((BASE - DAY).date(), 1, 1, 107),
        (BASE.date(), 2, 2, 514),
        ((BASE + DAY).date(), 1, 1, 407),
    ]


async def test_a_range_without_turns_is_empty_and_says_what_was_deleted(
    ledger_db, ledger_store
) -> None:
    [source], _ = await conversation(ledger_db, ledger_store, [[asked(1, 100)]], thread_id="gone")
    # A fork's copy of a turn is no second one, whether the fork is still there or not.
    for fork in ("copy", "gone too"):
        await add_thread(ledger_db, ledger_store, fork)
        await add_turn(ledger_db, ledger_store, fork, fork_source_job_id=source)
    await ledger_db.execute("UPDATE agent_threads SET deleted_at = NOW() WHERE id LIKE 'gone%'")
    ranked = await ranking(ledger_store)
    assert (ranked.conversations, ranked.following) == ([], None)
    assert (ranked.activity, ranked.projects) == ([], [])
    assert (ranked.composition.recorded.total_tokens, ranked.composition.recorded.turns) == (0, 0)
    assert ranked.summary.model_dump() == {
        "conversations": 0,
        "conversations_observed": 0,
        "turns": 0,
        "main_requests": 0,
        "subagent_requests": 0,
        "compactions": 0,
        "peak_prompt_tokens": None,
        "deleted_conversation_runs": 1,
    }


async def test_a_conversation_shows_the_size_and_the_window_of_its_newest_request(
    ledger_db, ledger_store
) -> None:
    """A turn that runs may not have said how large its model's window is. An earlier one did."""

    async def shown(name: str, *turns: tuple[str, list[Any]]) -> tuple[int | None, int | None]:
        await add_thread(ledger_db, ledger_store, name)
        for turn_no, (model, records) in enumerate(turns, start=1):
            job = await add_turn(ledger_db, ledger_store, name, turn_no, model=model)
            await add_attempt(ledger_db, job, records)
        [listed] = (await ranking(ledger_store, q=name)).conversations
        return listed.latest_prompt_tokens, listed.context_window

    def at(minute: int, size: int | None, **facts: int) -> Any:
        return asked(minute, size, at=BASE + timedelta(minutes=minute), facts=facts)

    def window(size: int) -> Note:
        return Note(no=0, facts={"context_window": size})

    large, small = [at(1, 20), window(1000)], [at(5, 30), window(32)]
    assert await shown("Both said", ("large", large), ("small", small)) == (30, 32)
    assert await shown("The first said", ("m", large), ("m", [at(5, 30)])) == (30, 1000)
    assert await shown("Another model", ("large", large), ("m", [at(5, 30)])) == (30, None)
    # A request says its own, and one without a size leaves the last known one.
    asks = [at(1, 20, context_window=500), at(5, None)]
    assert await shown("One request", ("m", asks)) == (20, 500)


class _Watched:
    """A pool of one connection that also explains every statement it runs."""

    def __init__(self, conn) -> None:
        self._conn = conn
        #: What each statement read, and the settings it ran with.
        self.plans: list[dict[str, Any]] = []
        self.settings: set[tuple[str, ...]] = set()

    @asynccontextmanager
    async def acquire(self):
        yield self

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def _explain(self, statement: str, args: tuple[Any, ...]) -> None:
        [plan] = json.loads(
            await self._conn.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {statement}", *args)
        )
        self.plans.append(plan["Plan"])
        self.settings.add(await _settings(self._conn))

    async def fetch(self, statement: str, *args: Any) -> Any:
        await self._explain(statement, args)
        return await self._conn.fetch(statement, *args)

    async def fetchrow(self, statement: str, *args: Any) -> Any:
        await self._explain(statement, args)
        return await self._conn.fetchrow(statement, *args)


async def _settings(conn) -> tuple[str, ...]:
    return tuple([await conn.fetchval(f"SHOW {name}") for name in ("jit", "plan_cache_mode")])


def _nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Every step of an executed plan."""
    return [plan, *(each for child in plan.get("Plans", ()) for each in _nodes(child))]


async def test_a_long_history_is_read_turn_by_turn(ledger_db, ledger_store) -> None:
    """Whatever the planner knows. A plan for a few rows, used on thousands, took it seconds."""
    turns = 3_000
    await bulk_history(
        ledger_db, ledger_store, user_id=OWNER, runs=turns, span_days=400, reported=True
    )
    tables = ("agent_threads", "agent_jobs", "agent_attempts", "agent_attempt_totals")
    now = datetime.now(UTC)
    async with ledger_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_attempt_totals
               SET requests = 1, subagent_requests = 0, peak_prompt_tokens = 9, compactions = 0,
                   recorded = '{"assistant": [5, 1]}', carried = '{}', texts_cut = FALSE"""
        )
        await conn.execute("SET jit = on")
        before = await _settings(conn)
        # As a table is counted while a transaction fills it.
        counted_empty = [
            f"UPDATE pg_class SET reltuples = 0 WHERE oid = ANY('{{{', '.join(empty)}}}'::regclass[])"
            for empty in [*combinations(tables, 1), *combinations(tables, 2), tables]
        ]
        counted = f"ANALYZE {', '.join(tables)}"
        for learned in ("VACUUM ANALYZE agent_threads", *counted_empty, counted):
            await conn.execute(counted)
            await conn.execute(
                "DELETE FROM pg_statistic WHERE starelid = ANY($1::regclass[])", list(tables)
            )
            await conn.execute(learned)
            watched = _Watched(conn)
            store = SimpleNamespace(context_insights=PostgresContextInsights(watched))
            ranked = await ranking(store, sort="peak", since=now - 500 * DAY, until=now)
            assert ranked.summary.main_requests == turns
            assert ranked.composition.recorded.total_tokens > 5 * turns
            assert watched.settings == {("off", "force_custom_plan")}
            assert watched.plans
            for plan in watched.plans:
                _reads_turn_by_turn(plan, turns)
        # Nothing stays on the connection for whoever has it next.
        assert await _settings(conn) == before
        await conn.execute("RESET jit")


def _reads_turn_by_turn(plan: dict[str, Any], turns: int) -> None:
    scans = _nodes(plan)
    rows = sum(int(scan["Actual Rows"]) * int(scan["Actual Loops"]) for scan in scans)
    assert rows < 40 * turns
    # A conversation is found by its id. Through another index each turn walks all of it.
    for scan in scans:
        if scan.get("Relation Name") == "agent_threads" and scan["Actual Loops"] > 1:
            assert scan["Index Name"] in {"agent_threads_pkey", "uq_agent_threads_owner"}
            assert "Index Cond" in scan


async def test_all_time_is_every_turn_since_the_owners_first(
    ledger_db, ledger_store, monkeypatch
) -> None:
    """On every part of the Usage page, over the API and the real store."""
    turns = 150
    expected = await bulk_history(
        ledger_db, ledger_store, user_id=OWNER, runs=turns, span_days=400, reported=True
    )
    await bulk_history(ledger_db, ledger_store, user_id=OTHER, runs=40, span_days=10, reported=True)
    use_session_secret(monkeypatch)
    app = FastAPI()
    app.include_router(owner_usage_api.router)
    app.include_router(context_api.router)

    async def agent_access(_owner: str) -> AgentAccess:
        return AgentAccess(allowed=True, permissions=["agent.use"])

    ledger_store.local_accounts = SESSIONS
    app.dependency_overrides[get_owner_directory] = lambda: SimpleNamespace(
        agent_access=agent_access
    )
    app.dependency_overrides[get_storage] = lambda: ledger_store
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {SESSIONS.sign_in(OWNER)}"},
        params={"range": "all"},
    ) as http:
        tokens, resources, insights = [
            (await http.get(f"/v1/agent/usage/{part}")).json()
            for part in ("tokens", "resources", "context")
        ]
    assert tokens["summary"]["run_count"] == turns
    assert tokens["summary"]["totals"]["tokens_out"] == expected
    assert sum(week["usage"]["run_count"] for week in tokens["days"]) == turns
    assert tokens["period"]["bucket"] == "week"
    assert tokens["period"]["since"] == resources["period"]["since"] == insights["period"]["since"]
    assert insights["summary"]["conversations"] == turns
    assert len(insights["conversations"]) == 25 and insights["next_cursor"]
    # Each listed conversation's usage is the server's own sum of its turns.
    for listed in insights["conversations"]:
        assert listed["usage"]["run_count"] == listed["attempts"] == 1
        assert listed["usage"]["totals"]["tokens_out"] == BULK_OUTPUT_TOKENS
        assert listed["peak_prompt_tokens"] is None
