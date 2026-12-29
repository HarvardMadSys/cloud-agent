"""The Context view and Context insights: the owner's own, bounded, and never cached."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from itertools import product
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.context_values import answer, overview, turn
from tests.support.owners import SESSIONS, use_session_secret
from tests.support.usage import FakeUsageSums, reported_run

from cloud_agent.accounts.agent_access import AgentAccess
from cloud_agent.api import context
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.domain.context_insights import (
    ContextComposition,
    ContextInsightsSummary,
    ContextRange,
    ContextRanking,
    ConversationContext,
    InsightsFilters,
    RankingPlace,
    RecordedComposition,
)
from cloud_agent.domain.conversation_context import (
    CarriedText,
    CarriedTexts,
    LeftOut,
    RequestContext,
    SpanText,
)
from cloud_agent.ports.admin_queries import UsageQueryUnavailable, UsageSelection

NOW = datetime(2026, 10, 15, 12, tzinfo=UTC)
_THREAD = "/v1/agent/jobs/j1/thread/context"
_USAGE = "/v1/agent/usage/context"
#: Every read of a conversation: its path and parameters, and what it asks of the store.
_READS = {
    "": ({}, "overview"),
    "/timing": ({}, "times"),
    "/dna": ({"from": 0, "to": 59}, "carried"),
    "/requests/812:14": ({}, "request"),
    "/content/812:14/output": ({}, "text"),
    "/commands": ({}, "command_executions"),
}


def _conversation(thread_id: str) -> ConversationContext:
    return ConversationContext(
        thread_id=thread_id,
        latest_job_id=f"{thread_id}-j1",
        turns=1,
        last_turn_at=NOW,
        runtimes=["codex"],
        models=["m"],
        attempts=1,
        main_requests=2,
        subagent_requests=0,
        compactions=0,
    )


def _ranking(*thread_ids: str, **known: Any) -> ContextRanking:
    summary = ContextInsightsSummary(
        conversations=9,
        conversations_observed=9,
        main_requests=18,
        subagent_requests=0,
        compactions=0,
        deleted_conversation_runs=0,
    )
    return ContextRanking(
        conversations=[_conversation(thread_id) for thread_id in thread_ids],
        following=known.pop("following", None),
        summary=summary,
        **known,
    )


@pytest.fixture()
def app(monkeypatch):
    use_session_secret(monkeypatch)
    application = FastAPI()
    application.include_router(context.router)
    # Whatever these routes read, whichever part of the store has it.
    reads = AsyncMock()
    for _, method in _READS.values():
        getattr(reads, method).return_value = None
    reads.ranking.return_value = _ranking("athr_1", "athr_2")
    reads.first_record_at.return_value = None
    owners = AsyncMock()
    owners.agent_access.side_effect = lambda owner: AgentAccess(
        allowed=True, permissions=["agent.use"]
    )
    usage = FakeUsageSums()
    storage = SimpleNamespace(
        conversation_contexts=reads,
        command_executions=reads,
        context_insights=reads,
        owner_usage=reads,
        local_accounts=SESSIONS,
        admin_usage=usage,
    )
    application.dependency_overrides[get_owner_directory] = lambda: owners
    application.dependency_overrides[get_storage] = lambda: storage
    application.state.reads = reads
    application.state.usage = usage
    return application


async def _get(app, path, *, owner="owner-1", **params):
    headers = {"Authorization": f"Bearer {SESSIONS.sign_in(owner)}"} if owner else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        return await http.get(path, headers=headers, params=params)


@pytest.mark.parametrize("path", _READS)
async def test_a_conversation_is_read_for_its_owner_and_absent_for_anyone_else(app, path) -> None:
    params, method = _READS[path]
    read = getattr(app.state.reads, method)
    assert (await _get(app, _THREAD + path, owner=None, **params)).status_code == 401
    read.assert_not_awaited()
    response = await _get(app, _THREAD + path, **params)
    assert response.status_code == 404
    assert response.json()["detail"]["error"]["type"] == "not_found"
    asked = read.await_args
    assert "j1" in (*asked.args, asked.kwargs.get("job_id"))
    assert asked.kwargs["user_id"] == "owner-1"


#: A text of 5 tokens that the request ``812:14`` carried.
_TEXT = CarriedText(812, 9, "output", 9, 0, "tool_results", 5, 20, False, False, "Bash")


def _carried() -> CarriedTexts:
    read = overview([turn(1, 812)], [answer(812, 14, 100)]).requests
    sources = read.conversation.sources_of(read[0])
    return CarriedTexts(
        requests=read, sources={0: sources}, texts={(812, 0): [_TEXT]}, capped=False
    )


@pytest.mark.parametrize(
    ("path", "assemble", "found", "says"),
    [
        pytest.param(
            "",
            "assemble_thread_context",
            overview([turn(1, 812)], [answer(812, 14, 100)]),
            lambda body: body["latest"]["point"]["span_id"] == "812:14",
            id="view",
        ),
        pytest.param(
            "/timing",
            "assemble_timing",
            [],
            lambda body: (body["active_ms"], body["segments"]) == (0, []),
            id="timing",
        ),
        pytest.param(
            "/dna",
            "window_bands",
            _carried(),
            lambda body: (
                body["requests"][0]["items"]
                == [["j1", "user", 10], ["812:9:output", "tool_results", 5]]
            ),
            id="bands",
        ),
        pytest.param(
            "/requests/812:14",
            "assemble_request",
            RequestContext(
                index=0,
                carried=_carried(),
                previews={"812:9:output": "a.txt"},
                left_out=LeftOut(
                    compacted=0, superseded_attempts=1, subagent=0, this_request_output=0
                ),
                marks=[],
            ),
            lambda body: (
                [entry["preview"] for entry in body["reconstructed"]["entries"]] == ["", "a.txt"]
            ),
            id="opened request",
        ),
    ],
)
async def test_a_long_conversation_is_put_together_off_the_event_loop_and_never_cached(
    app, monkeypatch, path, assemble, found, says
) -> None:
    """The walk over it must not hold up every other request on the loop."""
    threads: list[threading.Thread] = []
    original = getattr(context, assemble)

    def recorded(*args, **kwargs):
        threads.append(threading.current_thread())
        return original(*args, **kwargs)

    monkeypatch.setattr(context, assemble, recorded)
    params, method = _READS[path]
    getattr(app.state.reads, method).return_value = found
    response = await _get(app, _THREAD + path, **params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert says(response.json())
    assert threads
    assert threading.main_thread() not in threads


@pytest.mark.parametrize(
    "address", ["5", "0:1", "1:-1", "1:01", "1:2147483648", "9223372036854775808:1", "a:b"]
)
async def test_an_address_that_no_step_has_is_absent_before_any_read(app, address) -> None:
    for path in (f"/requests/{address}", f"/content/{address}/input"):
        assert (await _get(app, _THREAD + path)).status_code == 404
    app.state.reads.request.assert_not_awaited()
    app.state.reads.text.assert_not_awaited()


_LONGEST = 2**63 - 1
_PROJECT = "aproj_" + "0" * 16


@pytest.mark.parametrize(
    ("path", "within", "beyond"),
    [
        (
            "/dna",
            [{"from": 0, "to": 59}, {"from": 7, "to": 7}, {"from": _LONGEST, "to": _LONGEST}],
            [
                {"from": 0, "to": 60},
                {"from": 5, "to": 4},
                {"from": -1, "to": 0},
                {"from": _LONGEST + 1, "to": _LONGEST + 1},
                {"from": 0},
            ],
        ),
        (
            "/content/812:14/output",
            [{"offset": 0}, {"offset": 10_000_000}],
            [{"offset": -1}, {"offset": 10_000_001}],
        ),
        ("/content/812:14/both", [], [{}]),
        (
            "/commands",
            [{"limit": 1}, {"limit": 200}, {"q": "x" * 200, "program": "x" * 200}],
            [
                {"limit": 0},
                {"limit": 201},
                {"q": "x" * 201},
                {"program": "x" * 201},
                {"cursor": "x" * 2049},
                {"filter": "everything"},
                {"sort": "random"},
            ],
        ),
    ],
)
async def test_a_read_of_a_conversation_is_bounded(app, path, within, beyond) -> None:
    for params in beyond:
        response = await _get(app, _THREAD + path, **params)
        assert response.status_code == 422, params
    app.state.reads.assert_not_awaited()
    assert not app.state.reads.method_calls
    for params in within:
        # Asked, and not found.
        assert (await _get(app, _THREAD + path, **params)).status_code == 404, params


@pytest.mark.parametrize(
    ("offset", "read", "total", "following"),
    [
        (0, 20_000, 50_000, 20_000),
        (20_000, 20_000, 50_000, 40_000),
        (40_000, 10_000, 50_000, None),
        # A cut text ends where what is stored of it does, and an offset beyond it has nothing.
        (60_000, 0, 50_000, None),
    ],
)
async def test_a_text_is_read_in_windows(app, offset, read, total, following) -> None:
    app.state.reads.text.return_value = SpanText(
        kind="tool", name="Bash", text="é" * read, chars=total, cut=True
    )
    response = await _get(app, f"{_THREAD}/content/812:14/output", offset=offset)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "offset": offset,
        "text": "é" * read,
        "total_chars": total,
        "truncated": True,
        "next_offset": following,
    }
    app.state.reads.text.assert_awaited_once_with(
        "j1", user_id="owner-1", span=(812, 14), side="output", offset=offset, limit=20_000
    )


async def test_the_commands_of_a_conversation_are_listed_as_they_were_asked_for(app) -> None:
    page = {
        "generated_at": NOW.isoformat(),
        "slow_cutoff_ms": 10_000,
        "summary": {
            "total": 2,
            "settled": 1,
            "failed": 1,
            "failure_rate": 1.0,
            "running": 1,
            "unknown": 0,
            "cumulative_ms": 1200,
            "durations_known": 1,
            "durations_missing": 1,
            "duration_basis": "recorded",
            "background": 0,
        },
        "coverage": {
            "executions_total": 2,
            "executions_covered": 2,
            "truncated": False,
            "copied_jobs_excluded": 0,
            "unsupported_runtimes": [],
        },
        "counts": {"all": 2, "failed": 1, "slow": 0, "background": 0},
        "attention": {"slowest": None, "failing": None, "repeats": None, "background": 0},
        "programs": [{"name": "git", "count": 2, "share": 1.0}],
        "executions": [],
        "page": {"total": 2, "next_cursor": None},
        "program": None,
    }
    app.state.reads.command_executions.return_value = page
    asked = {"filter": "failed", "sort": "slowest", "q": "git", "program": "git", "cursor": "c"}
    response = await _get(app, f"{_THREAD}/commands", **asked)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["summary"]["failed"] == 1
    app.state.reads.command_executions.assert_awaited_once_with(
        job_id="j1", user_id="owner-1", limit=50, **asked
    )
    app.state.reads.command_executions.side_effect = ValueError("Not a cursor of this list.")
    response = await _get(app, f"{_THREAD}/commands", cursor="c")
    assert response.status_code == 422
    assert response.json()["detail"]["error"]["type"] == "invalid_cursor"


async def test_the_usage_page_ranks_the_owners_conversations_with_what_each_used(app) -> None:
    assert (await _get(app, _USAGE, owner=None)).status_code == 401
    app.state.reads.ranking.assert_not_awaited()
    run = reported_run(tokens_in=100, tokens_out=10)
    app.state.usage.groups = {"thread_id": {"athr_2": run}}
    recorded = RecordedComposition(categories=[], total_tokens=7, turns=3, turns_truncated=0)
    app.state.reads.ranking.return_value = _ranking(
        "athr_1",
        "athr_2",
        activity=[],
        projects=[],
        composition=ContextComposition(recorded=recorded),
    )
    response = await _get(app, _USAGE, range="30d", sort="peak", limit=2)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    since, until = (datetime.fromisoformat(body["period"][end]) for end in ("since", "until"))
    app.state.reads.ranking.assert_awaited_once_with(
        ContextRange("owner-1", since, until, InsightsFilters()), sort="peak", after=None, limit=2
    )
    # A conversation that nothing reported the use of says so. It is not zero.
    assert {each["thread_id"]: each["usage"] for each in body["conversations"]} == {
        "athr_1": None,
        "athr_2": run.model_dump(mode="json"),
    }
    [(selection, keys, _)] = app.state.usage.asked
    assert (selection, keys) == (
        UsageSelection(
            user_id="owner-1", since=since, until=until, thread_ids=["athr_1", "athr_2"]
        ),
        ("thread_id",),
    )
    assert body["summary"]["conversations"] == 9
    assert body["composition"]["recorded"]["total_tokens"] == 7
    assert (body["activity"], body["projects"], body["next_cursor"]) == ([], [], None)


async def test_a_page_without_conversations_asks_for_no_usage(app) -> None:
    app.state.reads.ranking.return_value = _ranking()
    app.state.usage.error = UsageQueryUnavailable()
    response = await _get(app, _USAGE)
    assert (response.status_code, response.json()["conversations"]) == (200, [])


async def test_conversations_whose_usage_cannot_be_read_are_refused(app) -> None:
    app.state.usage.error = UsageQueryUnavailable()
    response = await _get(app, _USAGE)
    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "usage_temporarily_unavailable"


async def test_filters_reach_the_ranking_without_the_spaces_around_them(app) -> None:
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    day = {"day_since": today, "day_until": today + timedelta(days=1)}
    for params, filters in (
        ({"q": "  Login ", "temporary": "true"}, InsightsFilters(q="Login", temporary=True)),
        ({"repo": "acme/web", "q": " "}, InsightsFilters(repo="acme/web")),
        ({"project_id": _PROJECT}, InsightsFilters(project_id=_PROJECT)),
        ({"day": today.date().isoformat()}, InsightsFilters(**day)),
    ):
        response = await _get(app, _USAGE, **params)
        assert response.status_code == 200, response.text
        [compared] = app.state.reads.ranking.await_args.args
        assert compared.filters == filters


async def test_a_later_page_goes_on_where_the_first_ended_and_keeps_its_interval(app) -> None:
    last = RankingPlace(number=1000, at=NOW, thread_id="athr_1")
    app.state.reads.ranking.return_value = _ranking("athr_1", following=last)
    app.state.reads.first_record_at.return_value = datetime(2026, 9, 1, 8, tzinfo=UTC)
    asked = {"range": "all", "sort": "peak", "limit": 1, "q": "Login", "repo": "acme/web"}
    first = (await _get(app, _USAGE, **asked)).json()
    [compared] = app.state.reads.ranking.await_args.args
    # Meanwhile the owner's records begin earlier, and time went on.
    app.state.reads.first_record_at.return_value = datetime(2026, 1, 1, tzinfo=UTC)
    second = await _get(app, _USAGE, **asked, cursor=first["next_cursor"])
    assert second.status_code == 200, second.text
    app.state.reads.ranking.assert_awaited_with(compared, sort="peak", after=last, limit=1)
    for bound in ("since", "until"):
        assert second.json()["period"][bound] == first["period"][bound]


async def test_a_list_is_not_continued_from_a_place_in_another_one(app) -> None:
    app.state.reads.ranking.return_value = _ranking("athr_1", following=RankingPlace(0, NOW, "a"))
    lists = [
        {},
        {"sort": "peak"},
        {"range": "30d"},
        {"q": "Login"},
        {"repo": "acme/web"},
        {"repo": "acme/api"},
        {"project_id": _PROJECT},
        {"project_id": _PROJECT[:-1] + "1"},
        {"temporary": "true"},
        {"day": datetime.now(UTC).date().isoformat()},
    ]
    cursors = [(await _get(app, _USAGE, **each)).json()["next_cursor"] for each in lists]
    app.state.reads.ranking.reset_mock()
    for asked, (other, cursor) in product(lists, zip(lists, cursors, strict=True)):
        if asked != other:
            response = await _get(app, _USAGE, **asked, cursor=cursor)
            assert response.status_code == 422, (asked, other)
    assert (await _get(app, _USAGE, cursor="nope")).status_code == 422
    app.state.reads.ranking.assert_not_awaited()


async def test_a_bad_filter_of_the_usage_page_is_refused_before_the_list_is_read(app) -> None:
    yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    for params in (
        {"sort": "cost"},
        {"range": "90d"},
        {"limit": 0},
        {"limit": 51},
        {"cursor": "x" * 2049},
        {"q": "x" * 201},
        {"repo": "x" * 513},
        {"repo": " "},
        {"project_id": "aproj_1"},
        {"repo": "acme/web", "temporary": "true"},
        {"repo": "acme/web", "project_id": _PROJECT},
        {"project_id": _PROJECT, "temporary": "true"},
        {"day": "yesterday"},
        {"range": "today", "day": yesterday},
        # The calendar has no day after it, to end it at.
        {"day": "9999-12-31"},
    ):
        response = await _get(app, _USAGE, **params)
        assert response.status_code == 422, params
    app.state.reads.ranking.assert_not_awaited()
    longest = {"q": "x" * 200, "repo": "x" * 512, "limit": 50}
    assert (await _get(app, _USAGE, **longest)).status_code == 200
