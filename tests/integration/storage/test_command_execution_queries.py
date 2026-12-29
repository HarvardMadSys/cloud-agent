"""Command executions against a real database."""

from __future__ import annotations

import json

import pytest
from tests.support.agent_jobs import create_job as _create_job

from cloud_agent.context.command_executions import SLOW_COMMAND_MS

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

OWNER = "commands-owner"
OTHER = "commands-other"

_CLONE_THREAD_SQL = """
    INSERT INTO agent_threads
    SELECT (jsonb_populate_record(NULL::agent_threads, to_jsonb(t) || jsonb_build_object(
        'id', $2::text, 'user_id', $3::text, 'title', $4::text))).*
    FROM agent_threads t WHERE t.id = $1
"""

_CLONE_JOB_SQL = """
    INSERT INTO agent_jobs
    SELECT (jsonb_populate_record(NULL::agent_jobs, to_jsonb(j) || jsonb_build_object(
        'id', $2::text, 'thread_id', $3::text, 'user_id', $4::text, 'parent_job_id', $5::text,
        'turn_no', $6::int, 'native_turn_no', $6::int, 'state', 'succeeded',
        'task_prompt', $7::text, 'created_at', NOW(), 'current_attempt_id', NULL,
        'runtime', $8::text, 'model', 'm'))).*
    FROM agent_jobs j WHERE j.id = $1
"""


async def _conversation(
    db,
    store,
    thread_id: str,
    *,
    user_id: str = OWNER,
    turns: int = 1,
    runtime: str = "claude-code",
    state: str = "succeeded",
) -> list[dict]:
    job = await _create_job(store, user_id="commands-template")
    async with db.acquire() as conn:
        await conn.execute(
            _CLONE_THREAD_SQL, job["thread_id"], thread_id, user_id, f"Title {thread_id}"
        )
        parent = None
        created = []
        for turn in range(1, turns + 1):
            job_id = f"{thread_id}-j{turn}"
            await conn.execute(
                _CLONE_JOB_SQL,
                job["id"],
                job_id,
                thread_id,
                user_id,
                parent,
                turn,
                "prompt",
                runtime,
            )
            await conn.execute("UPDATE agent_jobs SET state = $2 WHERE id = $1", job_id, state)
            attempt_id = await conn.fetchval(
                "INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner,"
                " lease_generation, lease_expires_at, status, started_at, finished_at)"
                " VALUES ($1, $2, 1, 'cmd-test', 1, NOW(), 'finished', NOW(), NOW())"
                " RETURNING id",
                job_id,
                thread_id,
            )
            created.append({"job_id": job_id, "attempt_id": attempt_id})
            parent = job_id
    return created


async def _events(db, job_id: str, attempt_id: int, rows: list[tuple[str, dict]]) -> None:
    async with db.acquire() as conn:
        start = await conn.fetchval(
            "SELECT COALESCE(MAX(seq), 0) FROM agent_job_events WHERE attempt_id = $1",
            attempt_id,
        )
        for offset, (kind, payload) in enumerate(rows, start=1):
            await conn.execute(
                "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)"
                " VALUES ($1, $2, $3, $4, $5::jsonb)",
                job_id,
                attempt_id,
                start + offset,
                kind,
                json.dumps(payload),
            )


def _bash(call_id: str, command: str, **input_extra) -> tuple[str, dict]:
    return (
        "tool_use",
        {"name": "Bash", "id": call_id, "input": {"command": command, **input_extra}},
    )


def _done(call_id: str, content: str = "ok", **extra) -> tuple[str, dict]:
    return ("tool_result", {"tool_use_id": call_id, "content": content, "is_error": False, **extra})


async def test_the_owners_commands_are_assembled_with_summary_and_programs(ledger_db, ledger_store):
    turns = await _conversation(ledger_db, ledger_store, "athr_cmd", turns=2)
    await _events(
        ledger_db,
        "athr_cmd-j1",
        turns[0]["attempt_id"],
        [
            _bash("c1", "cd /work && git status"),
            ("tool_result", {"tool_use_id": "c1", "content": "clean", "exit_code": 0}),
            _bash("c2", "npm test"),
            ("tool_result", {"tool_use_id": "c2", "content": "1 failed", "exit_code": 1}),
        ],
    )
    result = await ledger_store.command_executions.command_executions(
        job_id="athr_cmd-j1", user_id=OWNER
    )
    assert result is not None
    assert result["summary"]["total"] == 2
    assert result["summary"]["failed"] == 1
    assert result["summary"]["settled"] == 2
    assert [program["name"] for program in result["programs"]] == ["git", "npm"]
    assert result["slow_cutoff_ms"] == SLOW_COMMAND_MS


async def test_another_owner_and_a_deleted_conversation_read_as_absent(ledger_db, ledger_store):
    await _conversation(ledger_db, ledger_store, "athr_cmd_priv")
    assert (
        await ledger_store.command_executions.command_executions(
            job_id="athr_cmd_priv-j1", user_id=OTHER
        )
        is None
    )
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_threads SET deleted_at = NOW() WHERE id = 'athr_cmd_priv'")
    assert (
        await ledger_store.command_executions.command_executions(
            job_id="athr_cmd_priv-j1", user_id=OWNER
        )
        is None
    )


async def test_each_runtimes_recorded_command_shape_is_read(ledger_db, ledger_store):
    for runtime, top in [
        ("codex", {"name": "commandExecution", "id": "x1", "command": "ls -la"}),
        ("pi", {"name": "bash", "id": "x2", "input": {"command": "pwd"}}),
        ("opencode", {"name": "bash", "id": "x3", "input": {"command": "make"}}),
        ("kilo", {"name": "bash", "id": "x4", "input": {"command": "go test"}}),
    ]:
        [turn] = await _conversation(ledger_db, ledger_store, f"athr_{runtime}", runtime=runtime)
        await _events(
            ledger_db,
            turn["job_id"],
            turn["attempt_id"],
            [
                ("tool_use", top),
                ("tool_result", {"tool_use_id": top["id"], "content": "x", "exit_code": 0}),
            ],
        )
        result = await ledger_store.command_executions.command_executions(
            job_id=turn["job_id"], user_id=OWNER
        )
        assert result is not None, runtime
        assert result["summary"]["total"] == 1, runtime
        assert result["executions"][0]["status"] == "completed", runtime


async def test_a_delayed_result_and_polls_are_one_execution(ledger_db, ledger_store):
    [turn] = await _conversation(ledger_db, ledger_store, "athr_poll")
    await _events(
        ledger_db,
        turn["job_id"],
        turn["attempt_id"],
        [
            (
                "tool_use",
                {
                    "name": "Bash",
                    "id": "c1",
                    "input": {"command": "npm run dev", "run_in_background": True},
                },
            ),
            (
                "tool_result",
                {"tool_use_id": "c1", "content": "started", "status": "running", "shellId": "s1"},
            ),
            ("tool_use", {"name": "BashOutput", "id": "p1", "input": {"session_id": "s1"}}),
            ("tool_result", {"tool_use_id": "p1", "content": "ready", "session_id": "s1"}),
            ("tool_use", {"name": "BashOutput", "id": "p2", "input": {"session_id": "s1"}}),
            ("tool_result", {"tool_use_id": "p2", "content": "listening", "session_id": "s1"}),
        ],
    )
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    assert result["summary"]["total"] == 1
    assert result["executions"][0]["background"] is True
    assert result["executions"][0]["output_preview"] == "listening"


async def test_a_duplicate_event_row_is_one_execution_and_a_repeat_is_not(ledger_db, ledger_store):
    [turn] = await _conversation(ledger_db, ledger_store, "athr_dup")
    await _events(
        ledger_db,
        turn["job_id"],
        turn["attempt_id"],
        [
            _bash("c1", "pytest -q"),
            _bash("c1", "pytest -q"),
            _done("c1"),
            _bash("c2", "pytest -q"),
            _done("c2"),
        ],
    )
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    assert result["summary"]["total"] == 2
    assert result["attention"]["repeats"] == {"command": "pytest -q", "count": 2}


async def test_long_command_and_output_move_bounded(ledger_db, ledger_store):
    [turn] = await _conversation(ledger_db, ledger_store, "athr_long")
    command = "grep -n " + "z" * 9_000
    await _events(
        ledger_db,
        turn["job_id"],
        turn["attempt_id"],
        [
            _bash("c1", command),
            ("tool_result", {"tool_use_id": "c1", "content": "y" * 9_000, "exit_code": 0}),
        ],
    )
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    execution = result["executions"][0]
    assert execution["command_truncated"] is True
    assert len(execution["output_preview"]) <= 2_000
    assert execution["output_truncated"] is True


async def test_multiline_heredoc_command_keeps_its_subject(ledger_db, ledger_store):
    [turn] = await _conversation(ledger_db, ledger_store, "athr_heredoc")
    await _events(
        ledger_db,
        turn["job_id"],
        turn["attempt_id"],
        [
            _bash("c1", "cd /w && cat <<'EOF' > probe.txt\none\ntwo\nEOF"),
            _done("c1"),
        ],
    )
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    assert result["executions"][0]["program"] == "cat"
    assert "\n" in result["executions"][0]["command"]


async def test_filters_sort_and_search_agree_across_a_page_walk(ledger_db, ledger_store):
    [turn] = await _conversation(ledger_db, ledger_store, "athr_page")
    rows: list[tuple[str, dict]] = []
    for index in range(7):
        rows.append(_bash(f"c{index}", f"git log -{index}"))
        rows.append(
            (
                "tool_result",
                {"tool_use_id": f"c{index}", "content": "x", "exit_code": 0 if index != 3 else 1},
            )
        )
    await _events(ledger_db, turn["job_id"], turn["attempt_id"], rows)

    asked = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER, sort="latest", limit=3
    )
    seen = [execution["id"] for execution in asked["executions"]]
    cursor = asked["page"]["next_cursor"]
    while cursor:
        nxt = await ledger_store.command_executions.command_executions(
            job_id=turn["job_id"], user_id=OWNER, sort="latest", limit=3, cursor=cursor
        )
        seen.extend(execution["id"] for execution in nxt["executions"])
        cursor = nxt["page"]["next_cursor"]
    assert len(seen) == 7 and len(set(seen)) == 7

    failed = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER, filter="failed"
    )
    assert failed["counts"] == {"all": 7, "failed": 1, "slow": 0, "background": 0}
    assert failed["page"]["total"] == 1
    assert failed["summary"]["total"] == 7

    searched = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER, q="log -5"
    )
    assert searched["counts"]["all"] == 1


async def test_a_conversation_over_the_bound_reports_its_true_total(ledger_db, ledger_store):
    [turn] = await _conversation(ledger_db, ledger_store, "athr_big")
    rows: list[tuple[str, dict]] = []
    for index in range(60):
        rows.append(_bash(f"c{index}", f"true {index}"))
        rows.append(("tool_result", {"tool_use_id": f"c{index}", "content": "", "exit_code": 0}))
    await _events(ledger_db, turn["job_id"], turn["attempt_id"], rows)
    page = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER, limit=10
    )
    assert page["summary"]["total"] == 60
    assert page["coverage"]["executions_total"] == 60
    assert page["coverage"]["truncated"] is False
    assert len(page["executions"]) == 10


async def test_results_of_every_turn_in_the_conversation_are_matched(ledger_db, ledger_store):
    """A result belongs to its own attempt; a first turn's page must not
    swallow the later turns' results or leave them unknown."""
    turns = await _conversation(ledger_db, ledger_store, "athr_multi", turns=3)
    for index, turn in enumerate(turns, start=1):
        await _events(
            ledger_db,
            turn["job_id"],
            turn["attempt_id"],
            [
                _bash("c1", f"git log -{index}"),
                _done("c1", f"out{index}", exit_code=0),
            ],
        )
    page = await ledger_store.command_executions.command_executions(
        job_id=turns[0]["job_id"], user_id=OWNER, limit=100
    )
    assert page["summary"]["total"] == 3
    assert page["summary"]["settled"] == 3
    assert {execution["output_preview"] for execution in page["executions"]} == {
        "out1",
        "out2",
        "out3",
    }


async def test_a_poll_result_matched_only_by_the_polls_own_id(ledger_db, ledger_store):
    """A poll's result names the poll's call id, not a repeated session id."""
    [turn] = await _conversation(ledger_db, ledger_store, "athr_poll_id")
    await _events(
        ledger_db,
        turn["job_id"],
        turn["attempt_id"],
        [
            (
                "tool_use",
                {
                    "name": "Bash",
                    "id": "c1",
                    "input": {"command": "npm run dev", "run_in_background": True},
                },
            ),
            # Claude's launch acknowledgement: the session id is here.
            ("tool_result", {"tool_use_id": "c1", "content": "started", "shellId": "s1"}),
            ("tool_use", {"name": "BashOutput", "id": "p1", "input": {"bash_id": "s1"}}),
            # The poll's result names only the poll's id; no session id at all.
            ("tool_result", {"tool_use_id": "p1", "content": "ready"}),
            ("tool_use", {"name": "BashOutput", "id": "p2", "input": {"bash_id": "s1"}}),
            ("tool_result", {"tool_use_id": "p2", "content": "listening", "exit_code": 0}),
        ],
    )
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    assert result["summary"]["total"] == 1
    assert result["executions"][0]["output_preview"] == "listening"
    assert result["executions"][0]["status"] == "completed"


async def test_a_native_structured_launch_ack_is_not_completion(ledger_db, ledger_store):
    """Claude's structured output names the session and proves no completion."""
    [turn] = await _conversation(ledger_db, ledger_store, "athr_structured")
    await _events(
        ledger_db,
        turn["job_id"],
        turn["attempt_id"],
        [
            (
                "tool_use",
                {
                    "name": "Bash",
                    "id": "c1",
                    "input": {"command": "npm run dev", "run_in_background": True},
                },
            ),
            (
                "tool_result",
                {
                    "tool_use_id": "c1",
                    "content": "Command running in background",
                    "structured_output": {"shellId": "s1", "background": True},
                },
            ),
        ],
    )
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    execution = result["executions"][0]
    assert execution["background"] is True
    # The launch acknowledgement does not prove the process finished.
    assert execution["status"] == "unknown"
    assert execution["exit_code"] is None


async def test_a_continued_executions_duration_spans_to_the_final_poll(ledger_db, ledger_store):
    """A launch acknowledged after 1s and finished after 60s is not 1s."""
    [turn] = await _conversation(ledger_db, ledger_store, "athr_duration")
    async with ledger_db.acquire() as conn:
        rows = [
            (
                1,
                "tool_use",
                {
                    "name": "Bash",
                    "id": "c1",
                    "input": {"command": "npm run dev", "run_in_background": True},
                },
                0,
            ),
            (2, "tool_result", {"tool_use_id": "c1", "content": "started", "shellId": "s1"}, 1),
            (3, "tool_use", {"name": "BashOutput", "id": "p1", "input": {"bash_id": "s1"}}, 30),
            (4, "tool_result", {"tool_use_id": "p1", "content": "still", "status": "running"}, 31),
            (5, "tool_use", {"name": "BashOutput", "id": "p2", "input": {"bash_id": "s1"}}, 59),
            (6, "tool_result", {"tool_use_id": "p2", "content": "done", "exit_code": 0}, 60),
        ]
        for seq, kind, payload, offset in rows:
            await conn.execute(
                "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload,"
                " created_at) VALUES ($1, $2, $3, $4, $5::jsonb,"
                " TIMESTAMPTZ '2026-10-30 09:00:00+00'"
                " + make_interval(secs => $6::double precision))",
                turn["job_id"],
                turn["attempt_id"],
                seq,
                kind,
                json.dumps(payload),
                float(offset),
            )
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    execution = result["executions"][0]
    assert execution["duration_basis"] == "events"
    assert 59_000 <= execution["duration_ms"] <= 61_000


async def test_every_calls_result_comes_from_one_read(ledger_db, ledger_store):
    [turn] = await _conversation(ledger_db, ledger_store, "athr_many")
    rows = []
    for index in range(201):
        rows += [_bash(f"c{index}", f"echo {index}"), _done(f"c{index}", str(index), exit_code=0)]
    await _events(ledger_db, turn["job_id"], turn["attempt_id"], rows)
    logged = []
    held = [await ledger_db.acquire() for _ in range(ledger_db.get_size())]
    for conn in held:
        conn.add_query_logger(logged.append)
    for conn in held:
        await ledger_db.release(conn)
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    assert result["summary"]["settled"] == 201
    assert result["coverage"]["results_partial"] is False
    assert len([entry for entry in logged if "command_executions_results" in entry.query]) == 1


async def test_unrelated_results_cannot_crowd_a_commands_result(
    ledger_db, ledger_store, monkeypatch
):
    """A late command result survives more unrelated results than one batch bound."""
    from cloud_agent.storage.repositories import command_execution_queries as queries

    monkeypatch.setattr(queries, "RESULTS_BATCH_LIMIT", 5)
    [turn] = await _conversation(ledger_db, ledger_store, "athr_crowd")
    rows = []
    for index in range(12):
        rows.append(("tool_use", {"name": "Read", "id": f"r{index}", "input": {"path": "x"}}))
        rows.append(("tool_result", {"tool_use_id": f"r{index}", "content": "x"}))
    rows.append(("tool_use", {"name": "Bash", "id": "cmd", "input": {"command": "pytest"}}))
    rows.append(("tool_result", {"tool_use_id": "cmd", "content": "ok", "exit_code": 0}))
    await _events(ledger_db, turn["job_id"], turn["attempt_id"], rows)
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    assert result["summary"]["total"] == 1
    assert result["executions"][0]["status"] == "completed"
    assert result["executions"][0]["output_preview"] == "ok"
    assert result["coverage"]["truncated"] is False


async def test_the_result_bound_crossing_is_reported_partial(ledger_db, ledger_store, monkeypatch):
    """More poll/result rows than one batch bound must not be called complete."""
    from cloud_agent.storage.repositories import command_execution_queries as queries

    monkeypatch.setattr(queries, "RESULTS_BATCH_LIMIT", 8)
    [turn] = await _conversation(ledger_db, ledger_store, "athr_bound")
    rows = [
        (
            "tool_use",
            {
                "name": "Bash",
                "id": "c1",
                "input": {"command": "npm run dev", "run_in_background": True},
            },
        )
    ]
    rows.append(("tool_result", {"tool_use_id": "c1", "content": "started", "shellId": "s1"}))
    for index in range(12):
        rows.append(
            ("tool_use", {"name": "BashOutput", "id": f"p{index}", "input": {"bash_id": "s1"}})
        )
        rows.append(("tool_result", {"tool_use_id": f"p{index}", "content": f"poll {index}"}))
    rows.append(("tool_result", {"tool_use_id": "p11", "content": "done", "exit_code": 0}))
    await _events(ledger_db, turn["job_id"], turn["attempt_id"], rows)
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    assert result["summary"]["total"] == 1
    # The batch bound was reached, so the read says some outcomes may be missing.
    assert result["coverage"]["results_partial"] is True


async def test_a_large_native_structured_result_keeps_its_exit_status(ledger_db, ledger_store):
    """Over 4 KiB of structured stdout must not truncate the exit code away."""
    [turn] = await _conversation(ledger_db, ledger_store, "athr_big_structured")
    await _events(
        ledger_db,
        turn["job_id"],
        turn["attempt_id"],
        [
            ("tool_use", {"name": "Bash", "id": "c1", "input": {"command": "pytest -q"}}),
            (
                "tool_result",
                {
                    "tool_use_id": "c1",
                    "content": "failed",
                    "structured_output": {
                        "stdout": "x" * 20_000,
                        "stderr": "y" * 8_000,
                        "exitCode": 7,
                    },
                },
            ),
        ],
    )
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    execution = result["executions"][0]
    assert execution["status"] == "failed"
    assert execution["exit_code"] == 7


async def test_a_large_structured_background_launch_keeps_its_shell_id(ledger_db, ledger_store):
    [turn] = await _conversation(ledger_db, ledger_store, "athr_big_shell")
    await _events(
        ledger_db,
        turn["job_id"],
        turn["attempt_id"],
        [
            (
                "tool_use",
                {
                    "name": "Bash",
                    "id": "c1",
                    "input": {"command": "npm run dev", "run_in_background": True},
                },
            ),
            (
                "tool_result",
                {
                    "tool_use_id": "c1",
                    "content": "started",
                    "structured_output": {
                        "stdout": "z" * 30_000,
                        "shellId": "s1",
                        "background": True,
                    },
                },
            ),
            ("tool_use", {"name": "BashOutput", "id": "p1", "input": {"bash_id": "s1"}}),
            ("tool_result", {"tool_use_id": "p1", "content": "done", "exit_code": 0}),
        ],
    )
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    assert result["summary"]["total"] == 1
    assert result["executions"][0]["status"] == "completed"


async def test_a_poll_only_cap_is_reported_partial(ledger_db, ledger_store, monkeypatch):
    """Sparse results mean the poll bound, not a result bound, loses the end."""
    from cloud_agent.storage.repositories import command_execution_queries as queries

    monkeypatch.setattr(queries, "RESULTS_BATCH_LIMIT", 5)
    [turn] = await _conversation(ledger_db, ledger_store, "athr_poll_cap")
    rows = [
        (
            "tool_use",
            {
                "name": "Bash",
                "id": "c1",
                "input": {"command": "npm run dev", "run_in_background": True},
            },
        )
    ]
    rows.append(("tool_result", {"tool_use_id": "c1", "content": "started", "shellId": "s1"}))
    # Eight polls, most with no result at all: only the poll bound is reached.
    for index in range(8):
        rows.append(
            ("tool_use", {"name": "BashOutput", "id": f"p{index}", "input": {"bash_id": "s1"}})
        )
    rows.append(("tool_result", {"tool_use_id": "p7", "content": "done", "exit_code": 0}))
    await _events(ledger_db, turn["job_id"], turn["attempt_id"], rows)
    result = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    assert result["summary"]["total"] == 1
    assert result["coverage"]["results_partial"] is True


async def test_claude_codes_background_commands_end_as_it_recorded(ledger_db, ledger_store):
    """The records are those of Claude Code 2.1.337."""
    first, second = await _conversation(ledger_db, ledger_store, "athr_tasks", turns=2)

    def launched(call_id: str, task_id: str, **answer) -> list[tuple[str, dict]]:
        structured = {"stdout": "", "interrupted": False, "backgroundTaskId": task_id}
        return [
            _bash(call_id, f"sleep 1; echo {call_id}", **answer),
            _done(call_id, f"Running with ID: {task_id}", structured_output=structured),
        ]

    def ended(call_id: str, task_id: str, status: str) -> tuple[str, dict]:
        names = {"tool_use_id": call_id, "task_id": task_id, "status": status}
        return "lifecycle", {"phase": "background_task_ended", **names}

    await _events(
        ledger_db,
        first["job_id"],
        first["attempt_id"],
        [
            *launched("c1", "b1", run_in_background=True),
            ended("c1", "b1", "completed"),
            # Its time ran out, so Claude Code let it go on in the background.
            *launched("c2", "b2"),
            *launched("c3", "b3", run_in_background=True),
            ("tool_use", {"name": "TaskStop", "id": "s3", "input": {"task_id": "b3"}}),
            _done("s3", "Successfully stopped task: b3"),
            *launched("c4", "b4", run_in_background=True),
            ("tool_use", {"name": "TaskOutput", "id": "r4", "input": {"task_id": "b4"}}),
            _done("r4", "out", structured_output={"task": {"task_id": "b4", "status": "failed"}}),
            *launched("c5", "b5", run_in_background=True),
        ],
    )
    # The next turn ran no command.
    await _events(
        ledger_db, second["job_id"], second["attempt_id"], [ended("c2", "b2", "completed")]
    )

    read = await ledger_store.command_executions.command_executions(
        job_id=second["job_id"], user_id=OWNER
    )
    rows = {row["id"].split(":")[1]: row for row in read["executions"]}
    assert {call_id: row["status"] for call_id, row in rows.items()} == {
        "c1": "completed",
        "c2": "completed",
        "c3": "stopped",
        "c4": "failed",
        "c5": "unknown",
    }
    assert all(row["background"] for row in rows.values())
    assert rows["c1"]["duration_ms"] is not None
    assert rows["c2"]["duration_ms"] is None


@pytest.mark.parametrize(
    ("runtime", "tool", "content"),
    [
        ("claude-code", "Bash", "Exit code 3\n" + "x" * 5_000),
        (
            "pi",
            "bash",
            # A longer one is stored without its end, and with the code beside it.
            json.dumps([{"type": "text", "text": "x" * 3_000 + "\n\nCommand exited with code 3"}]),
        ),
    ],
    ids=["claude-code", "pi"],
)
async def test_a_failed_commands_stated_exit_code_is_read(
    ledger_db, ledger_store, runtime, tool, content
):
    [turn] = await _conversation(ledger_db, ledger_store, "athr_exit", runtime=runtime)
    await _events(
        ledger_db,
        turn["job_id"],
        turn["attempt_id"],
        [
            ("tool_use", {"name": tool, "id": "c1", "input": {"command": "exit 3"}}),
            ("tool_result", {"tool_use_id": "c1", "is_error": True, "content": content}),
        ],
    )

    read = await ledger_store.command_executions.command_executions(
        job_id=turn["job_id"], user_id=OWNER
    )
    [row] = read["executions"]
    assert (row["status"], row["exit_code"]) == ("failed", 3)
