"""Context profiles and owner usage ranges, against a real database."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.context_queries import (
    BASE,
    BULK_OUTPUT_TOKENS,
    OTHER,
    OWNER,
    bulk_history as _bulk_history,
    claude as _claude,
    events as _events,
    thread as _thread,
)
from tests.support.owners import SESSIONS, use_session_secret

from cloud_agent.accounts.agent_access import AgentAccess
from cloud_agent.api import context as context_api, owner_usage as owner_usage_api
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.context import context_view
from cloud_agent.context.context_insights import (
    ContextInsightsCursor,
    InsightsFilters,
    context_cursor_scope,
)
from cloud_agent.context.context_profile import CONTEXT_PROFILE_VERSION
from cloud_agent.context.context_view import assemble_thread_context
from cloud_agent.storage._sql.context import ASCII_CLASS, CJK_CLASS
from cloud_agent.storage.repositories import context_queries
from cloud_agent.usage.usage_batches import owner_usage
from cloud_agent_shared.request_prefix import measure
from cloud_agent_shared.text_tokens import estimate_from_counts, split_counts

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_a_thread_with_malformed_events_can_still_be_read(ledger_db, ledger_store):
    [turn] = await _thread(ledger_db, ledger_store, "athr_odd")
    await _events(
        ledger_db,
        turn,
        [
            ("lifecycle", {"phase": {"name": "init"}}),
            ("lifecycle", {"phase": "started", "context_injections": [{"names": 1}]}),
            _claude("msg_a", 2**70),
            _claude("msg_b", 1000),
        ],
    )

    result = await ledger_store.context_queries.thread_context(job_id=turn, user_id=OWNER)

    assert result is not None
    assert result["attempts"][0]["profile"]["requests"][-1][3] == 1010


async def test_thread_context_is_the_owners_and_reads_real_payloads(
    ledger_db, ledger_store, monkeypatch
):
    [first, second] = await _thread(ledger_db, ledger_store, "athr_ctx", turns=2)
    await _events(
        ledger_db,
        first,
        [
            ("lifecycle", {"phase": "init", "model": "m"}),
            _claude("msg_a", 1000),
            ("tool_result", {"tool_use_id": "t", "content": "x" * 100_000}),
            _claude("msg_a", 1000),
            _claude("msg_b", 30_000),
            ("lifecycle", {"phase": "result", "context_windows": {"m": 200_000}}),
        ],
    )
    await _events(
        ledger_db,
        second,
        [
            (
                "lifecycle",
                {
                    "phase": "compact_boundary",
                    "compaction": {"trigger": "auto", "pre_tokens": 30_020},
                },
            ),
            _claude("msg_c", 4_000),
            (
                "raw",
                {
                    "protocol": "codex-app-server",
                    "text": "{}",
                    "notification": {"method": "item/agentMessage/delta", "params": {"delta": "x"}},
                },
            ),
        ],
    )
    other_thread = await _thread(ledger_db, ledger_store, "athr_stranger", user_id=OTHER)
    # Every Context read decodes the conversation's profiles; not on the loop.
    threads: list[threading.Thread] = []
    decode = context_queries._thread_result

    def recorded(*args):
        threads.append(threading.current_thread())
        return decode(*args)

    monkeypatch.setattr(context_queries, "_thread_result", recorded)

    assert (
        await ledger_store.context_queries.thread_context(job_id=other_thread[0], user_id=OWNER)
        is None
    )
    result = await ledger_store.context_queries.thread_context(job_id=second, user_id=OWNER)
    assert result is not None and result["thread_id"] == "athr_ctx"
    [p1, p2] = [attempt["profile"] for attempt in result["attempts"]]
    assert [point[3] for point in p1["requests"]] == [1010, 30_010]
    assert p1["summary"]["context_window"] == 200_000
    # The 100,000-character result moved as its length and character counts.
    results = p1["content"]["categories"]["tool_results"]
    assert (results["chars"], results["items"]) == (100_000, 1)
    assert results["tokens"] == 25_000
    assert p2["compactions"][0]["pre_tokens"] == 30_020
    assert [job["prompt_chars"] for job in result["jobs"]] == [400, 400]

    async with ledger_db.acquire() as conn:
        stored = await conn.fetch(
            "SELECT attempt_id, event_seq, reducer_version, main_requests, peak_prompt_tokens,"
            " compactions FROM agent_attempt_context_profiles ORDER BY attempt_id"
        )
    assert [(row["main_requests"], row["peak_prompt_tokens"]) for row in stored] == [
        (2, 30_010),
        (1, 4_010),
    ]
    assert {row["reducer_version"] for row in stored} == {CONTEXT_PROFILE_VERSION}

    # A new event invalidates only its attempt's profile.
    await _events(ledger_db, second, [_claude("msg_d", 9_000)])
    again = await ledger_store.context_queries.thread_context(job_id=first, user_id=OWNER)
    assert again is not None
    assert again["attempts"][1]["profile"]["summary"]["main_requests"] == 2
    # Both answered reads, derived and stored, decoded on a thread.
    assert len(threads) == 2 and threading.main_thread() not in threads

    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_threads SET deleted_at = NOW() WHERE id = 'athr_ctx'")
    assert await ledger_store.context_queries.thread_context(job_id=first, user_id=OWNER) is None


async def test_each_turns_prompt_reads_as_the_shared_estimator_counts_it(ledger_db, ledger_store):
    prompts = [
        "Fix the login redirect, then run make check.",
        "先看测试再改代码\uff0c然后提交。",  # a full-width comma, too
        "Review PR 42: 先 run tests, é then 한국어 ok 🚀",
        "",
    ]
    jobs = await _thread(ledger_db, ledger_store, "athr_prompts", turns=len(prompts))
    async with ledger_db.acquire() as conn:
        for job, prompt in zip(jobs, prompts, strict=True):
            await conn.execute("UPDATE agent_jobs SET task_prompt = $2 WHERE id = $1", job, prompt)
    result = await ledger_store.context_queries.thread_context(job_id=jobs[0], user_id=OWNER)
    assert [job["prompt_tokens"] for job in result["jobs"]] == [
        estimate_from_counts(*split_counts(prompt)) for prompt in prompts
    ]


async def test_dna_and_compositions_are_built_off_the_event_loop(
    ledger_db, ledger_store, monkeypatch
):
    """Locating requests, banding a window and composing a request: not on the loop."""
    [first, second] = await _thread(ledger_db, ledger_store, "athr_threads", turns=2)
    await _events(
        ledger_db,
        first,
        [
            _claude("msg_1", 1000),
            ("tool_use", {"name": "Read", "id": "toolu_1", "input": {"file_path": "a.py"}}),
            ("tool_result", {"tool_use_id": "toolu_1", "content": "x" * 50}),
            _claude("msg_2", 2000),
        ],
    )
    await _events(ledger_db, second, [_claude("msg_3", 3000)])
    threads: dict[str, list[threading.Thread]] = {}

    def record(name: str) -> None:
        built = getattr(context_queries, name)

        def recorded(*args):
            threads.setdefault(name, []).append(threading.current_thread())
            return built(*args)

        monkeypatch.setattr(context_queries, name, recorded)

    for name in ("_window_requests", "_window_bands", "_located_request", "_composition"):
        record(name)
    queries = ledger_store.context_queries
    bands = await queries.dna_bands(job_id=first, user_id=OWNER, first=0, last=2)
    assert bands is not None and [r.index for r in bands.requests] == [0, 1, 2]
    event_id = bands.requests[1].event_id
    composition = await queries.request_composition(job_id=first, user_id=OWNER, event_id=event_id)
    assert composition is not None and composition.request.event_id == event_id
    assert sorted(threads) == sorted(
        ["_window_requests", "_window_bands", "_located_request", "_composition"]
    )
    assert threading.main_thread() not in {t for ran in threads.values() for t in ran}

    use_session_secret(monkeypatch)
    app = FastAPI()
    app.include_router(context_api.router)

    class _Owners:
        async def agent_access(self, owner):
            return AgentAccess(allowed=True, permissions=["agent.use"])

    app.dependency_overrides[get_owner_directory] = lambda: _Owners()
    ledger_store.local_accounts = SESSIONS
    app.dependency_overrides[get_storage] = lambda: ledger_store
    headers = {"Authorization": f"Bearer {SESSIONS.sign_in(OWNER)}"}
    base = f"/v1/agent/jobs/{first}/thread/context"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        dna = await http.get(f"{base}/dna", params={"from": 0, "to": 2}, headers=headers)
        request = await http.get(f"{base}/requests/{event_id}", headers=headers)
    assert dna.status_code == request.status_code == 200
    assert dna.json() == bands.model_dump(mode="json")
    assert request.json() == composition.model_dump(mode="json")


async def test_insights_rank_page_and_report_unprofiled_attempts(ledger_db, ledger_store):
    for index, peak in enumerate([5_000, 90_000, 40_000]):
        [job] = await _thread(
            ledger_db, ledger_store, f"athr_r{index}", at=BASE + timedelta(hours=index)
        )
        await _events(ledger_db, job, [_claude(f"m{index}", peak)])
    [stranger] = await _thread(ledger_db, ledger_store, "athr_x", user_id=OTHER)
    await _events(ledger_db, stranger, [_claude("mx", 999_999)])
    since, until = BASE - timedelta(days=1), BASE + timedelta(days=1)

    first = await ledger_store.context_queries.insights_page(
        user_id=OWNER,
        since=since,
        until=until,
        sort="peak",
        cursor=None,
        limit=2,
        refresh_attempts=1,
        refresh_events=10_000,
        pending_cap=100,
    )
    # One attempt profiled this read; two still pending, and said so.
    assert first["refreshed"] == 1 and first["pending"] == 2

    drained = None
    for _ in range(3):
        drained = await ledger_store.context_queries.insights_page(
            user_id=OWNER,
            since=since,
            until=until,
            sort="peak",
            cursor=None,
            limit=2,
            refresh_attempts=10,
            refresh_events=10_000,
            pending_cap=100,
        )
    assert drained is not None and drained["pending"] == 0
    page = drained["page"]
    assert [row["thread_id"] for row in page] == ["athr_r1", "athr_r2", "athr_r0"]
    assert page[0]["peak_prompt_tokens"] == 90_010
    summary = drained["summary"]
    assert summary["conversations"] == 3
    assert summary["peak_prompt_tokens"] == 90_010  # the stranger's 999,999 is not here

    last = page[1]
    after = ContextInsightsCursor(
        scope=context_cursor_scope("peak", "7d", InsightsFilters()),
        since=since,
        until=until,
        number=int(last["sort_number"]),
        at=last["last_turn_at"],
        thread_id=last["thread_id"],
    )
    rest = await ledger_store.context_queries.insights_page(
        user_id=OWNER,
        since=since,
        until=until,
        sort="peak",
        cursor=after,
        limit=2,
        refresh_attempts=10,
        refresh_events=10_000,
        pending_cap=100,
    )
    assert [row["thread_id"] for row in rest["page"]] == ["athr_r0"]


def _unsized(usage_id: str) -> tuple[str, dict]:
    """A block of a request whose endpoint counted nothing as it began."""
    return (
        "message",
        {
            "text": "answer",
            "usage": {"input_tokens": 0, "output_tokens": 0},
            "usage_id": usage_id,
        },
    )


async def test_insights_tell_an_unreported_size_from_a_small_one(ledger_db, ledger_store):
    late = {"input_tokens": 100, "cache_read_input_tokens": 48_000, "output_tokens": 7}
    ended = ("lifecycle", {"phase": "result"})
    [at_the_end] = await _thread(ledger_db, ledger_store, "athr_late")
    await _events(
        ledger_db, at_the_end, [_unsized("m1"), ("usage", {"usage": late, "usage_id": "m1"}), ended]
    )
    [never] = await _thread(ledger_db, ledger_store, "athr_never")
    await _events(ledger_db, never, [_unsized("m1"), ended])
    before, after = await _thread(ledger_db, ledger_store, "athr_lost", turns=2)
    await _events(ledger_db, before, [_claude("m1", 5_000), ended])
    await _events(ledger_db, after, [_unsized("m2"), ended])

    insights = await ledger_store.context_queries.insights_page(
        user_id=OWNER,
        since=BASE - timedelta(days=1),
        until=BASE + timedelta(days=1),
        sort="peak",
        cursor=None,
        limit=10,
        refresh_attempts=10,
        refresh_events=10_000,
        pending_cap=100,
    )
    assert [
        (
            row["thread_id"],
            row["peak_prompt_tokens"],
            row["latest_prompt_tokens"],
            row["main_requests"],
        )
        for row in insights["page"]
    ] == [
        ("athr_late", 48_100, 48_100, 1),
        # Its newest request has no size: the one before it is not the latest.
        ("athr_lost", 5_010, None, 2),
        ("athr_never", None, None, 1),
    ]
    # Shown as the tasks "with request sizes recorded".
    assert insights["summary"]["conversations_observed"] == 2
    assert insights["summary"]["main_requests"] == 4


def _codex(method: str, params: dict) -> tuple[str, dict]:
    notification = {"method": method, "params": {"threadId": "th", **params}}
    return ("raw", {"protocol": "codex-app-server", "text": "{}", "notification": notification})


async def test_a_codex_call_shows_its_size_and_window_in_context_and_insights(
    ledger_db, ledger_store
):
    [job] = await _thread(ledger_db, ledger_store, "athr_codex")
    call = {
        "input_tokens": 1_200,
        "cache_read_tokens": 1_000,
        "cache_write_tokens": 0,
        "output_tokens": 9,
        "context_window": 272_000,
    }
    child = {"agent_thread_id": "sub", "input_tokens": 80_000, "usage_id": "codex:sub:80009"}
    earlier = {
        "total": {"totalTokens": 700},
        "last": {"inputTokens": 690, "cachedInputTokens": 600, "outputTokens": 10},
        "modelContextWindow": 128_000,
    }
    await _events(
        ledger_db,
        job,
        [
            # The last call of the run before it, which Codex replays as it resumes.
            _codex("thread/tokenUsage/updated", {"turnId": "t1", "tokenUsage": earlier}),
            _codex("turn/started", {"turn": {"id": "t2"}}),
            ("usage", {**call, "usage_id": "codex:th:1909"}),
            ("usage", {**call, **child}),
        ],
    )

    context = await ledger_store.context_queries.thread_context(job_id=job, user_id=OWNER)
    assert context is not None
    [profile] = [attempt["profile"] for attempt in context["attempts"]]
    assert [point[3:7] for point in profile["requests"]] == [[1_200, 1_000, 0, 200]]
    assert profile["summary"]["context_window"] == 272_000
    assert profile["summary"]["subagent_requests"] == 1

    insights = await ledger_store.context_queries.insights_page(
        user_id=OWNER,
        since=BASE - timedelta(days=1),
        until=BASE + timedelta(days=1),
        sort="peak",
        cursor=None,
        limit=10,
        refresh_attempts=10,
        refresh_events=10_000,
        pending_cap=100,
    )
    [row] = insights["page"]
    assert (row["peak_prompt_tokens"], row["latest_prompt_tokens"], row["main_requests"]) == (
        1_200,
        1_200,
        1,
    )


async def test_all_sums_every_run_beyond_one_selections_bound(ledger_db, ledger_store, monkeypatch):
    # The sums across selections, not the size of one: a 100-run selection
    # bound, read by the routes as well, splits 150 runs as 10,000 would split more.
    monkeypatch.setitem(owner_usage.__kwdefaults__, "max_runs", 100)
    runs = 150
    expected = await _bulk_history(
        ledger_db, ledger_store, user_id=OWNER, runs=runs, span_days=400, reported=True
    )
    await _bulk_history(
        ledger_db, ledger_store, user_id=OTHER, runs=40, span_days=10, reported=True
    )
    first = await ledger_store.owner_usage.first_record_at(OWNER)
    assert first is not None and first < BASE + timedelta(days=1)

    since = first.replace(hour=0, minute=0, second=0, microsecond=0)
    usage = await owner_usage(
        ledger_store.admin_usage, user_id=OWNER, since=since, until=datetime.now(UTC), size="week"
    )
    assert usage.batches >= 2
    assert usage.summary.run_count == runs
    assert usage.summary.totals is not None
    assert usage.summary.totals.tokens_out == expected
    assert sum(bucket.usage.run_count for bucket in usage.buckets) == runs

    # The same through the routes, with the range the page sends.
    use_session_secret(monkeypatch)
    app = FastAPI()
    app.include_router(owner_usage_api.router)
    app.include_router(context_api.router)

    class _Owners:
        async def agent_access(self, owner):
            return AgentAccess(allowed=True, permissions=["agent.use"])

    app.dependency_overrides[get_owner_directory] = lambda: _Owners()
    ledger_store.local_accounts = SESSIONS
    app.dependency_overrides[get_storage] = lambda: ledger_store
    headers = {"Authorization": f"Bearer {SESSIONS.sign_in(OWNER)}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        tokens = (
            await http.get("/v1/agent/usage/tokens", params={"range": "all"}, headers=headers)
        ).json()
        resources = (
            await http.get("/v1/agent/usage/resources", params={"range": "all"}, headers=headers)
        ).json()
        insights = (
            await http.get("/v1/agent/usage/context", params={"range": "all"}, headers=headers)
        ).json()
    assert tokens["summary"]["run_count"] == runs
    assert tokens["summary"]["totals"]["tokens_out"] == expected
    assert tokens["period"]["bucket"] == "week"
    assert tokens["period"]["since"] == resources["period"]["since"] == insights["period"]["since"]
    assert insights["summary"]["conversations"] == runs
    assert len(insights["conversations"]) == 25 and insights["next_cursor"]
    # Each listed conversation's usage is the server's own sum of its runs.
    for conversation in insights["conversations"]:
        assert conversation["usage"]["run_count"] == 1
        assert conversation["usage"]["totals"]["tokens_out"] == BULK_OUTPUT_TOKENS
    # No request was reported: no size is presented, least of all as zero.
    assert all(c["peak_prompt_tokens"] is None for c in insights["conversations"])
    assert all(c["attempts"] == 1 for c in insights["conversations"])


async def _event_id(db, job_id: str, seq: int) -> int:
    async with db.acquire() as conn:
        return await conn.fetchval(
            "SELECT e.id FROM agent_job_events e JOIN agent_attempts a ON a.id = e.attempt_id"
            " WHERE a.job_id = $1 AND e.seq = $2",
            job_id,
            seq,
        )


async def test_request_composition_reads_carried_content_and_the_cli_account(
    ledger_db, ledger_store
):
    [first, second] = await _thread(ledger_db, ledger_store, "athr_req", turns=2)
    big = "def f():\n    return '中文'\n" * 400
    await _events(
        ledger_db,
        first,
        [
            # A bridge's turn-start read, as OpenCode and Kilo send it.
            (
                "lifecycle",
                {
                    "phase": "context_snapshot",
                    "snapshot": {
                        "v": 2,
                        "source": "opencode_session_messages",
                        "status": "ok",
                        "observed": "turn_start",
                        "categories": [{"key": "system_prompt", "tokens": None, "exposed": False}],
                        "entries": [{"category": "user_messages", "label": "user", "tokens": 3}],
                    },
                },
            ),
            _claude("msg_1", 1000),
            ("tool_use", {"name": "Read", "id": "toolu_1", "input": {"file_path": "a.py"}}),
            ("tool_result", {"tool_use_id": "toolu_1", "content": big}),
            _claude("msg_1b", 2000),
        ],
    )
    await _events(
        ledger_db,
        second,
        [
            # Claude's start-up line: its tool menu and MCP servers, no sizes.
            (
                "lifecycle",
                {
                    "phase": "init",
                    "model": "claude-sonnet-4-5",
                    "harness": {
                        "tools": ["Bash", "mcp__github__search_code"],
                        "mcp_servers": [{"name": "github", "status": "connected"}],
                    },
                },
            ),
            ("lifecycle", {"phase": "compact_boundary", "compaction": {"trigger": "auto"}}),
            ("lifecycle", {"phase": "compaction_summary", "text": "摘要 summary", "chars": 10}),
            _claude("msg_2", 5000),
            ("message", {"text": "helper", "parent_tool_use_id": "toolu_x"}),
            _claude("msg_3", 6000),
        ],
    )
    [stranger] = await _thread(ledger_db, ledger_store, "athr_req_x", user_id=OTHER)
    await _events(ledger_db, stranger, [_claude("msg_x", 1)])

    request_event = await _event_id(ledger_db, second, 6)
    composition = await ledger_store.context_queries.request_composition(
        job_id=first, user_id=OWNER, event_id=request_event
    )
    assert composition is not None
    rebuilt = composition.reconstructed
    categories = {c.key: c for c in rebuilt.categories}
    # Turn 1 and both prompts went in before the compaction.
    assert rebuilt.excluded["compacted"] == 6
    assert categories["compaction_summary"].tokens == 2 + 2  # 摘要 + " summary"
    assert rebuilt.excluded["subagent"] == 1
    # The request's own block (seq 6) is not its input; the earlier reply is.
    assert categories["assistant"].entries == 1
    # Claude's start-up names, read at the turn's start: no sizes, and the
    # turn's earlier request and compaction came after it.
    native = composition.native
    assert native is not None and native["source"] == "claude_init"
    assert native["token_basis"] == "names_only"
    assert {(e["category"], e["label"]) for e in native["entries"]} == {
        ("tool_definitions", "Bash"),
        ("mcp_tools", "mcp__github__search_code"),
    }
    relation = composition.native_relation
    assert relation is not None and relation.requests_before == 1 and relation.compacted_since

    earlier = await ledger_store.context_queries.request_composition(
        job_id=first, user_id=OWNER, event_id=await _event_id(ledger_db, first, 2)
    )
    assert earlier is not None and earlier.native is not None
    assert earlier.native["observed"] == "turn_start"
    assert earlier.native["entries"][0]["label"] == "user"
    assert earlier.native_relation is not None and earlier.native_relation.requests_before == 0
    assert [e.label for e in earlier.reconstructed.entries] == ["prompt"]

    # The CJK-aware estimate is computed from Postgres's own counts.
    middle = await ledger_store.context_queries.request_composition(
        job_id=first, user_id=OWNER, event_id=await _event_id(ledger_db, second, 4)
    )
    assert middle is not None and middle.native_relation is not None
    assert middle.native_relation.requests_before == 0
    whole = await ledger_store.context_queries.request_composition(
        job_id=first, user_id=OWNER, event_id=await _event_id(ledger_db, first, 5)
    )
    assert whole is not None
    big_entry = next(e for e in whole.reconstructed.entries if e.category == "tool_results")
    assert big_entry.chars == len(big)
    assert big_entry.tokens == estimate_from_counts(*split_counts(big))

    # Stranger and wrong-conversation reads answer None.
    assert (
        await ledger_store.context_queries.request_composition(
            job_id=stranger, user_id=OWNER, event_id=request_event
        )
        is None
    )
    assert (
        await ledger_store.context_queries.request_composition(
            job_id=first, user_id=OTHER, event_id=request_event
        )
        is None
    )


async def test_a_request_sizes_text_in_every_script_as_the_view_does(ledger_db, ledger_store):
    """The breakdown and the bands left out what is neither ASCII nor CJK: most of a Russian text."""
    prompt = "Прочитай README и исправь тесты"
    texts = [
        "Fix the login redirect, then run make check.",
        "先看测试再改代码。",
        "Сначала прочитай тесты, затем исправь код.",
        "├──────┼──────┤\n│ done │ 3 ✓  │",
    ]
    [job] = await _thread(ledger_db, ledger_store, "athr_scripts")
    await ledger_db.execute("UPDATE agent_jobs SET task_prompt = $2 WHERE id = $1", job, prompt)
    results = [
        ("tool_result", {"tool_use_id": f"t{n}", "content": text}) for n, text in enumerate(texts)
    ]
    await _events(ledger_db, job, [*results, _claude("msg_1", 1000)])
    expected = {None: estimate_from_counts(*split_counts(prompt))}
    for seq, text in enumerate(texts, start=1):
        event = await _event_id(ledger_db, job, seq)
        expected[event] = estimate_from_counts(*split_counts(text))

    queries = ledger_store.context_queries
    request = await _event_id(ledger_db, job, len(texts) + 1)
    composition = await queries.request_composition(job_id=job, user_id=OWNER, event_id=request)
    assert composition is not None
    assert {e.event_id: e.tokens for e in composition.reconstructed.entries} == expected
    bands = await queries.dna_bands(job_id=job, user_id=OWNER, first=0, last=0)
    assert bands is not None
    assert [tokens for _, _, tokens in bands.requests[0].items] == list(expected.values())

    thread = await queries.thread_context(job_id=job, user_id=OWNER)
    assert thread is not None
    view = assemble_thread_context(
        thread_id=thread["thread_id"],
        generated_at=BASE,
        jobs=thread["jobs"],
        attempts=thread["attempts"],
    )
    categories = view.requests[0].categories
    assert categories is not None and sum(categories) == sum(expected.values())


@pytest.mark.parametrize("outside", [ASCII_CLASS, CJK_CLASS], ids=["ascii", "cjk"])
async def test_counting_takes_a_run_of_characters_out_at_once(ledger_db, outside):
    """A match for each character took most of a second for two megabytes of tool results."""
    matches = await ledger_db.fetchval(
        "SELECT COUNT(*) FROM regexp_matches($1, $2, 'g')", "й" * 1000, outside
    )
    assert matches == 1


async def test_request_composition_names_the_tools_its_meter_measured(ledger_db, ledger_store):
    [job] = await _thread(ledger_db, ledger_store, "athr_prefix")
    body = {
        "system": "You are a coding agent.",
        "tools": [{"name": "Bash", "input_schema": {}}, {"name": "mcp__session__x", "d": "y" * 99}],
    }
    record = measure("anthropic_messages", body, mode="passthrough")
    assert record is not None
    await _events(
        ledger_db,
        job,
        [
            ("lifecycle", {"phase": "request_prefix", "prefix": record}),
            _claude("msg_1", 1000),
        ],
    )
    composition = await ledger_store.context_queries.request_composition(
        job_id=job, user_id=OWNER, event_id=await _event_id(ledger_db, job, 2)
    )
    assert composition is not None and composition.prefix is not None
    prefix = composition.prefix
    assert prefix.system_chars == len("You are a coding agent.") and prefix.tool_count == 2
    # The stored record names the tools, the largest first.
    assert [tool.label for tool in prefix.tools] == ["mcp__session__x", "Bash"]


async def test_dna_and_compositions_serve_only_the_requests_the_view_returns(
    ledger_db, ledger_store, monkeypatch
):
    """The view returns its latest requests, cut here inside turn 1; reads serve only those."""
    monkeypatch.setattr(context_view, "MAX_VIEW_POINTS", 4)
    [first, second] = await _thread(ledger_db, ledger_store, "athr_cut", turns=2)
    await _events(
        ledger_db,
        first,
        [
            _claude("msg_1", 1000),
            ("tool_use", {"name": "Read", "id": "toolu_1", "input": {"file_path": "a.py"}}),
            ("tool_result", {"tool_use_id": "toolu_1", "content": "x" * 50}),
            _claude("msg_2", 2000),
        ],
    )
    await _events(
        ledger_db, second, [_claude("msg_3", 3000), _claude("msg_4", 4000), _claude("msg_5", 5000)]
    )
    queries = ledger_store.context_queries
    thread = await queries.thread_context(job_id=first, user_id=OWNER)
    assert thread is not None
    view = assemble_thread_context(
        thread_id=thread["thread_id"],
        generated_at=BASE,
        jobs=thread["jobs"],
        attempts=thread["attempts"],
    )
    assert [p.index for p in view.requests] == [1, 2, 3, 4]
    boundary = view.requests[0]
    first_events = [f"e{await _event_id(ledger_db, first, seq)}" for seq in range(1, 5)]

    # A window across the cut has the returned requests only, each as it reads alone.
    bands = await queries.dna_bands(job_id=first, user_id=OWNER, first=0, last=2)
    assert bands is not None
    assert [(r.index, r.event_id) for r in bands.requests] == [
        (p.index, p.event_id) for p in view.requests[:2]
    ]
    for request in bands.requests:
        alone = await queries.dna_bands(
            job_id=first, user_id=OWNER, first=request.index, last=request.index
        )
        assert alone is not None and alone.requests == [request]
    assert [key for key, _, _ in bands.requests[0].items] == [f"p{first}", *first_events[:3]]
    assert [key for key, _, _ in bands.requests[1].items] == [
        f"p{first}",
        f"p{second}",
        *first_events,
    ]
    before = await queries.dna_bands(job_id=first, user_id=OWNER, first=0, last=0)
    assert before is not None and before.requests == []

    # The cut's first request has its composition, the point the view returns.
    composition = await queries.request_composition(
        job_id=first, user_id=OWNER, event_id=boundary.event_id
    )
    assert composition is not None and composition.request == boundary
    assert [(e.category, e.label) for e in composition.reconstructed.entries] == [
        ("user_messages", "prompt"),
        ("tool_results", "Read"),
        ("tool_calls", "Read"),
        ("assistant", "assistant"),
    ]
    # The request before the cut is counted, not served.
    outside = await _event_id(ledger_db, first, 1)
    assert await queries.request_composition(job_id=first, user_id=OWNER, event_id=outside) is None


async def test_event_content_is_windowed_and_owner_scoped(ledger_db, ledger_store):
    [job] = await _thread(ledger_db, ledger_store, "athr_content")
    text = "中文行 line\n" * 5000
    await _events(ledger_db, job, [("tool_result", {"tool_use_id": "t", "content": text})])
    [stranger] = await _thread(ledger_db, ledger_store, "athr_content_x", user_id=OTHER)
    event_id = await _event_id(ledger_db, job, 1)
    first = await ledger_store.context_queries.event_content(
        job_id=job, user_id=OWNER, event_id=event_id, offset=0, limit=1000
    )
    assert first is not None and first["total_chars"] == len(text)
    assert first["text"] == text[:1000]
    later = await ledger_store.context_queries.event_content(
        job_id=job, user_id=OWNER, event_id=event_id, offset=1000, limit=1000
    )
    assert later is not None and later["text"] == text[1000:2000]
    # Another owner, or the owner through another conversation, reads nothing.
    assert (
        await ledger_store.context_queries.event_content(
            job_id=job, user_id=OTHER, event_id=event_id, offset=0, limit=10
        )
        is None
    )
    assert (
        await ledger_store.context_queries.event_content(
            job_id=stranger, user_id=OWNER, event_id=event_id, offset=0, limit=10
        )
        is None
    )
