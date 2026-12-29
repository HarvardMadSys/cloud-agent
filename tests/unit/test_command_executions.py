"""Command executions: recorded shapes, parsing, identity and page consistency."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from cloud_agent.context import command_program
from cloud_agent.context.command_executions import (
    MAX_COMMAND_CHARS,
    MAX_COMMAND_EXECUTIONS,
    MAX_OUTPUT_PREVIEW,
    SLOW_COMMAND_MS,
    assemble_command_executions,
    command_executions_page,
    parse_program,
)

T0 = datetime(2026, 10, 30, 9, tzinfo=UTC)


def job(
    job_id: str = "j1",
    turn_no: int = 1,
    *,
    state: str = "succeeded",
    runtime: str = "claude-code",
    copied: bool = False,
) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "turn_no": turn_no,
        "state": state,
        "runtime": runtime,
        "copied": copied,
    }


def call(
    event_id: int,
    *,
    attempt_id: int = 1,
    job_id: str = "j1",
    turn_no: int = 1,
    attempt_no: int = 1,
    call_id: str = "c1",
    command: str = "pytest -q",
    tool: str = "Bash",
    cwd: str | None = "/work",
    session: str | None = None,
    background: bool = False,
    duration_ms: int | None = None,
    attempt_status: str = "finished",
    second: int = 0,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "attempt_id": attempt_id,
        "job_id": job_id,
        "turn_no": turn_no,
        "attempt_no": attempt_no,
        "attempt_status": attempt_status,
        "event_type": "tool_use",
        "seq": event_id,
        "at": T0 + timedelta(seconds=second),
        "tool_name": tool,
        "call_id": call_id,
        "command_text": command,
        "command_chars": len(command),
        "cwd": cwd,
        "session_id": session,
        "background": background,
        "duration_ms": duration_ms,
        "timing_source": "message" if duration_ms is not None else None,
    }


def result(
    event_id: int,
    *,
    attempt_id: int = 1,
    job_id: str = "j1",
    call_id: str = "c1",
    content: str = "ok",
    is_error: bool = False,
    exit_code: int | None = None,
    session: str | None = None,
    status: str | None = None,
    structured_output: dict[str, Any] | None = None,
    second: int = 1,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "attempt_id": attempt_id,
        "job_id": job_id,
        "event_type": "tool_result",
        "seq": event_id,
        "at": T0 + timedelta(seconds=second),
        "tool_use_id": call_id,
        "command_text": None,
        "tool_name": None,
        "cwd": None,
        "session_id": session,
        "is_error": "true" if is_error else None,
        "exit_code": exit_code,
        "content": content,
        "content_chars": len(content),
        "status": status,
        "background": False,
        "structured_output": structured_output,
    }


def poll(
    event_id: int,
    *,
    attempt_id: int = 1,
    job_id: str = "j1",
    call_id: str = "poll-1",
    session: str = "s1",
    second: int = 2,
) -> dict[str, Any]:
    row = call(
        event_id,
        attempt_id=attempt_id,
        job_id=job_id,
        call_id=call_id,
        command="",
        session=session,
        second=second,
    )
    row["command_text"] = None
    return row


def build(rows: list[dict[str, Any]], jobs: list[dict[str, Any]] | None = None, total=None):
    return assemble_command_executions(
        thread_id="t1",
        generated_at=T0 + timedelta(minutes=5),
        jobs=jobs or [job()],
        rows=rows,
        executions_total=total,
    )


def test_the_parsed_program_skips_setup_and_names_the_subject():
    expected = [
        ("pytest -q", "pytest"),
        ("/usr/bin/git status", "git"),
        ("cd /tmp && ls -la", "ls"),
        ("FOO=bar BAZ=1 make test", "make"),
        ("cd /work", "shell"),
        # A trailing assignment names nothing, so the line is not grouped as `cd`.
        ("cd /tmp && FOO=1", "shell"),
        ("env -u HOME FOO=1 timeout 30 npm run build", "npm"),
        ("sudo -u root systemctl restart nginx", "systemctl"),
        ("if true; then echo hi; fi", "shell"),
        ("  ", "shell"),
        ("bash -c 'npm test'", "bash"),
        ("# run the tests; quietly\npytest -q", "pytest"),
        ("cd /work # it's the repository\nmake test", "make"),
        ("# nothing here", "shell"),
        ("FOO=a#b make", "make"),
        ("FOO=''#b make", "make"),
        ("#!/bin/bash\nls", "bash"),
    ]
    assert [(command, parse_program(command)) for command, _ in expected] == expected


#: Shell fragments that reach every branch of the tokenizer and resolver, and
#: strings a cache key must keep apart: lone surrogates, and a surrogate pair
#: spelled as two code points, which ``"\U0001f642 status"`` below spells as one.
_COMMAND_PIECES = (
    "git status",
    "npm test -- --run",
    "/usr/bin/make -j4",
    "./run.sh -x - --",
    "env -u HOME FOO=1 A_B=x=y",
    "sudo -u root -i",
    "timeout 1.5m nice -n 5",
    "time -f %e exec -a name",
    "command nohup builtin",
    "cd /tmp &&",
    "export A=1; source . ; pushd x",
    "if true; then fi",
    "for f in x; do done",
    "[[ -f x ]] || test -d y || eval z",
    "$HOME `pwd` x$y",
    '\'a b\' "c \\" d"',
    "'unterminated",
    '"open',
    "\\ x \\\n y",
    "<<'EOF'\nbody\nEOF",
    "2>&1 | head |& tee out.txt &",
    "( git log ) { make; } !",
    "\t\r\n;",
    "café 日本 🙂",
    "\ud83d\ude42 \ud800 x\udfff",
    "",
    "a" * 130,
)


def _count_resolutions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Empty the remembered programs and record each command the parser resolves."""
    resolved: list[str] = []
    resolve = command_program._parse_program

    def counting_resolve(command: str) -> str:
        resolved.append(command)
        return resolve(command)

    monkeypatch.setattr(command_program, "_parse_program", counting_resolve)
    command_program._PROGRAMS.clear()
    return resolved


def test_a_remembered_program_is_the_one_the_parser_resolves(monkeypatch):
    """Remembering changes no answer, and no two distinct commands share an entry."""
    rng = random.Random(1251)
    commands = [
        "".join(rng.choice(_COMMAND_PIECES) + rng.choice(("", " ", "  ")) for _ in range(size))
        for size in (rng.randrange(0, 9) for _ in range(3000))
    ]
    commands += [command.upper() for command in commands[:300]]
    # Look-alikes that a lossy key would merge: what ``ignore``, ``replace`` and
    # ``backslashreplace`` make of a lone surrogate, and a pair as UTF-16 sees it.
    commands += ["git", "git?", "git\\ud800", "git\ud800"]
    commands += ["\ud83d\ude42 status", "\U0001f642 status"]
    expected = [command_program._parse_program(command) for command in commands]
    distinct = list(dict.fromkeys(commands))
    resolved = _count_resolutions(monkeypatch)
    assert [parse_program(command) for command in commands] == expected
    assert resolved == distinct
    order = list(range(len(commands)))
    rng.shuffle(order)
    assert [parse_program(commands[i]) for i in order] == [expected[i] for i in order]
    assert resolved == distinct


def test_the_remembered_programs_forget_the_least_recently_used_first():
    """A lookup refreshes an entry, so a full cache drops the one used longest ago."""
    programs = command_program._RememberedPrograms(2)
    programs.put(b"a", ("git", "executable"))
    programs.put(b"b", ("make", "executable"))
    assert programs.get(b"a") == ("git", "executable")
    programs.put(b"c", ("shell", "shell"))
    assert programs.get(b"b") is None
    assert programs.get(b"a") == ("git", "executable")
    assert programs.get(b"c") == ("shell", "shell")


def test_four_reads_at_their_bound_polled_in_turn_resolve_no_command_again(monkeypatch):
    """Four dashboards at the read bound fit the cache, so their next polls tokenize nothing."""
    assert command_program._REMEMBERED_COMMANDS >= 4 * MAX_COMMAND_EXECUTIONS
    dashboards = []
    for dashboard in range(4):
        rows = []
        for index in range(MAX_COMMAND_EXECUTIONS):
            call_id = f"d{dashboard}-c{index}"
            command = f"pytest -q d{dashboard}/test_{index}.py"
            rows.append(call(2 * index + 1, call_id=call_id, command=command))
            rows.append(result(2 * index + 2, call_id=call_id, exit_code=0))
        dashboards.append(rows)
    resolved = _count_resolutions(monkeypatch)
    first = [command_executions_page(build(rows), limit=200) for rows in dashboards]
    assert len(resolved) == 4 * MAX_COMMAND_EXECUTIONS
    again = [command_executions_page(build(rows), limit=200) for rows in dashboards]
    assert len(resolved) == 4 * MAX_COMMAND_EXECUTIONS
    assert again == first


def test_success_failure_running_and_unknown_are_distinct():
    rows = [
        call(1, call_id="ok"),
        result(2, call_id="ok", exit_code=0),
        call(3, call_id="bad", second=3),
        result(4, call_id="bad", is_error=True, exit_code=2, second=4),
        call(5, call_id="run", second=5),
        call(6, call_id="gone", second=6),
    ]
    jobs = [job(state="succeeded")]
    assembly = build(rows, jobs)
    statuses = {record.id: record.status for record in assembly.records}
    assert statuses == {
        "1:ok": "completed",
        "1:bad": "failed",
        "1:run": "unknown",
        "1:gone": "unknown",
    }

    running = build(rows, [job(state="running")])
    statuses = {record.id: record.status for record in running.records}
    assert statuses["1:run"] == "running"


def test_a_missing_exit_code_is_unknown_and_not_zero():
    rows = [call(1), result(2, content="fine")]
    page = command_executions_page(build(rows))
    execution = page.executions[0]
    assert execution.status == "completed"
    assert execution.exit_code is None
    assert execution.tool_error is False


def test_a_tool_error_that_is_not_an_exit_code_still_fails():
    rows = [call(1), result(2, is_error=True)]
    page = command_executions_page(build(rows))
    assert page.executions[0].status == "failed"
    assert page.executions[0].exit_code is None


def test_a_delayed_result_and_later_polls_stay_one_execution():
    rows = [
        call(1, call_id="c1", session="s1", command="npm run dev", background=True),
        result(2, call_id="c1", content="started", session="s1", status="running"),
        poll(3, call_id="poll-1", session="s1"),
        result(4, call_id="poll-1", content="ready", session="s1"),
        poll(5, call_id="poll-2", session="s1"),
        result(6, call_id="poll-2", content="listening", session="s1", exit_code=0),
    ]
    page = command_executions_page(build(rows))
    assert page.summary.total == 1
    assert page.executions[0].id == "1:c1"
    assert page.executions[0].output_preview == "listening"
    assert page.executions[0].background is True
    assert page.executions[0].duration_basis == "events"


def test_a_running_poll_does_not_settle_the_execution():
    rows = [
        call(1, call_id="c1", session="s1", command="sleep 60"),
        poll(2, call_id="p1", session="s1"),
        result(3, call_id="p1", session="s1", content="still going", status="running"),
    ]
    page = command_executions_page(build(rows, [job(state="running")]))
    assert page.executions[0].status == "running"
    assert page.summary.running == 1


def test_duplicate_identities_are_merged_and_true_repeats_are_not():
    rows = [
        call(1, call_id="c1"),
        call(2, call_id="c1", cwd="/other"),
        result(3, call_id="c1", exit_code=0),
        # The same text under a new call id is a second, real execution.
        call(4, call_id="c2", second=4),
        result(5, call_id="c2", exit_code=0, second=5),
    ]
    page = command_executions_page(build(rows))
    assert page.summary.total == 2
    assert [execution.id for execution in page.executions] == ["1:c2", "1:c1"]
    assert page.executions[1].cwd == "/work"
    assert page.attention.repeats == {"command": "pytest -q", "count": 2}


def test_slow_cutoff_is_the_published_constant_and_a_zero_duration_counts():
    rows = [
        call(1, call_id="fast", duration_ms=0, second=0),
        result(2, call_id="fast", second=1),
        call(3, call_id="slow", duration_ms=SLOW_COMMAND_MS, second=2),
        result(4, call_id="slow", second=3),
    ]
    page = command_executions_page(build(rows), filter="slow")
    assert page.slow_cutoff_ms == SLOW_COMMAND_MS
    assert [execution.id for execution in page.executions] == ["1:slow"]
    assert page.counts.slow == 1
    assert page.counts.all == 2


def test_summary_uses_a_settled_denominator_and_calls_the_total_cumulative():
    rows = [
        call(1, call_id="a", duration_ms=1_500, second=0),
        result(2, call_id="a", exit_code=0, second=1),
        call(3, call_id="b", duration_ms=500, second=2),
        result(4, call_id="b", exit_code=1, second=3),
        call(5, call_id="c", second=4),
    ]
    page = command_executions_page(build(rows, [job(state="running")]))
    summary = page.summary
    assert summary.total == 3
    assert summary.settled == 2
    assert summary.failed == 1
    assert summary.failure_rate == pytest.approx(0.5)
    assert summary.cumulative_ms == 2_000
    assert summary.durations_known == 2
    assert summary.durations_missing == 1
    assert summary.duration_basis == "recorded"
    assert summary.running == 1


def test_failure_rate_is_null_rather_than_zero_with_no_denominator():
    page = command_executions_page(build([call(1)], [job(state="running")]))
    assert page.summary.settled == 0
    assert page.summary.failure_rate is None


def test_programs_rank_by_count_with_honest_shares():
    rows = [
        call(1, call_id="a", command="git status", second=0),
        call(2, call_id="b", command="git diff", second=1),
        call(3, call_id="c", command="npm test", second=2),
        call(4, call_id="d", command="cd /tmp", second=3),
    ]
    page = command_executions_page(build(rows))
    assert [(p.name, p.count) for p in page.programs] == [("git", 2), ("npm", 1), ("shell", 1)]
    assert page.programs[0].share == pytest.approx(0.5)


def test_wrappers_pipelines_and_heredocs_keep_the_subject_program():
    rows = [
        call(1, call_id="a", command="cd /w && env FOO=1 grep -rn needle src | head", second=0),
        call(2, call_id="b", command="cat <<'EOF' > probe.txt\n1\n2\nEOF", second=1),
        call(3, call_id="c", command="python3 - <<'PY'\nprint(1)\nPY", second=2),
    ]
    page = command_executions_page(build(rows))
    assert [execution.program for execution in page.executions] == ["python3", "cat", "grep"]


def test_long_command_and_output_are_bounded_and_marked():
    long_command = "grep -n " + "x" * (MAX_COMMAND_CHARS + 500)
    long_output = "y" * (MAX_OUTPUT_PREVIEW + 250)
    rows = [call(1, command=long_command), result(2, content=long_output)]
    execution = command_executions_page(build(rows)).executions[0]
    assert len(execution.command) == MAX_COMMAND_CHARS
    assert execution.command_truncated is True
    assert len(execution.output_preview) == MAX_OUTPUT_PREVIEW
    assert execution.output_truncated is True
    assert execution.output_chars > MAX_OUTPUT_PREVIEW


def test_multiline_commands_keep_their_text_and_parse_the_subject():
    rows = [call(1, command="cd /w && \\\n  pytest \\\n  -q")]
    execution = command_executions_page(build(rows)).executions[0]
    assert execution.command.startswith("cd /w &&")
    assert execution.program == "pytest"


def test_multiple_turns_attempts_and_runtimes_are_kept_apart():
    jobs = [
        job("j1", 1),
        job("j2", 2, runtime="codex"),
        job("j3", 3, runtime="pi", state="failed"),
    ]
    rows = [
        call(1, job_id="j1", turn_no=1, attempt_id=11, call_id="a"),
        result(2, job_id="j1", attempt_id=11, call_id="a", exit_code=0),
        call(
            3,
            job_id="j2",
            turn_no=2,
            attempt_id=12,
            call_id="a",
            command="ls",
            tool="commandExecution",
            second=2,
        ),
        result(4, job_id="j2", attempt_id=12, call_id="a", exit_code=0, second=3),
        call(
            5,
            job_id="j1",
            turn_no=1,
            attempt_id=21,
            call_id="a",
            command="ls",
            attempt_status="superseded",
            second=4,
        ),
        result(6, job_id="j1", attempt_id=21, call_id="a", exit_code=1, second=5),
        call(7, job_id="j3", turn_no=3, attempt_id=13, call_id="a", command="make", second=6),
    ]
    page = command_executions_page(build(rows, jobs))
    assert page.summary.total == 4
    assert {execution.attempt_id for execution in page.executions} == {11, 12, 21, 13}
    # The retried attempt is real history, listed and marked.
    assert [e.superseded for e in page.executions] == [False, True, False, False]


def test_copied_fork_turns_are_not_counted_and_are_reported():
    jobs = [job("j1", 1), job("copy", 2, copied=True)]
    rows = [call(1, job_id="j1")]
    page = command_executions_page(build(rows, jobs))
    assert page.summary.total == 1
    assert page.coverage.copied_jobs_excluded == 1


def test_unsupported_runtimes_are_named_and_add_no_rows():
    jobs = [job("j1", 1, runtime="unknown-agent")]
    rows = [call(1, job_id="j1")]
    page = command_executions_page(build(rows, jobs))
    assert page.summary.total == 0
    assert page.coverage.unsupported_runtimes == ["unknown-agent"]


def test_a_non_command_tool_of_a_supported_runtime_is_not_a_command():
    rows = [call(1, tool="Read", command="")]
    page = command_executions_page(build(rows))
    assert page.summary.total == 0


def test_search_narrows_the_counts_and_the_list_together():
    rows = [
        call(1, call_id="a", command="git status", second=0),
        call(2, call_id="b", command="git diff", second=1),
        call(3, call_id="c", command="npm test", second=2),
    ]
    page = command_executions_page(build(rows), q="git")
    assert page.counts.all == 2
    assert page.page.total == 2
    assert page.summary.total == 3
    assert [execution.command for execution in page.executions] == ["git diff", "git status"]


def test_search_matches_the_recorded_cwd_and_the_program():
    rows = [call(1, command="pytest -q", cwd="/srv/app")]
    assert command_executions_page(build(rows), q="/srv").counts.all == 1
    assert command_executions_page(build(rows), q="pytest").counts.all == 1
    assert command_executions_page(build(rows), q="missing").counts.all == 0


def test_program_narrowing_keeps_the_other_programs_ranked():
    rows = [
        call(1, call_id="a", command="git status", second=0),
        call(2, call_id="b", command="npm test", second=1),
    ]
    page = command_executions_page(build(rows), program="npm")
    assert page.counts.all == 1
    assert [program.name for program in page.programs] == ["git", "npm"]


def test_latest_and_slowest_sorts_agree_with_the_cursor_walk():
    rows: list[dict[str, Any]] = []
    for index in range(5):
        rows.append(
            call(1 + index * 2, call_id=f"c{index}", duration_ms=index * 1000, second=index)
        )
    page = command_executions_page(build(rows), sort="latest", limit=2)
    assert [execution.id for execution in page.executions] == ["1:c4", "1:c3"]
    assert page.page.total == 5
    second = command_executions_page(
        build(rows), sort="latest", limit=2, cursor=page.page.next_cursor
    )
    assert [execution.id for execution in second.executions] == ["1:c2", "1:c1"]
    third = command_executions_page(
        build(rows), sort="latest", limit=2, cursor=second.page.next_cursor
    )
    assert [execution.id for execution in third.executions] == ["1:c0"]
    assert third.page.next_cursor is None

    slowest = command_executions_page(build(rows), sort="slowest", limit=2)
    assert [execution.id for execution in slowest.executions] == ["1:c4", "1:c3"]
    # Ties fall back to recency, so two pages never repeat a row.
    tied = [call(11, call_id="x", duration_ms=5), call(12, call_id="y", duration_ms=5)]
    first = command_executions_page(build(tied), sort="slowest", limit=1)
    rest = command_executions_page(
        build(tied), sort="slowest", limit=1, cursor=first.page.next_cursor
    )
    assert first.executions[0].id != rest.executions[0].id


def test_a_cursor_from_another_filter_is_refused():
    rows = [call(1, call_id="a", command="git status"), call(2, call_id="b", command="npm test")]
    page = command_executions_page(build(rows), limit=1)
    with pytest.raises(ValueError):
        command_executions_page(build(rows), filter="failed", cursor=page.page.next_cursor)


def test_attention_reports_slowest_failing_and_background():
    rows = [
        call(1, call_id="a", command="make", duration_ms=SLOW_COMMAND_MS + 500, second=0),
        result(2, call_id="a", exit_code=1, second=1),
        call(3, call_id="b", command="make", duration_ms=SLOW_COMMAND_MS + 900, second=2),
        result(4, call_id="b", exit_code=1, second=3),
        call(5, call_id="c", command="npm start", background=True, second=4),
    ]
    attention = command_executions_page(build(rows)).attention
    assert attention.slowest is not None and attention.slowest.id == "1:b"
    assert attention.failing is not None
    assert (attention.failing.name, attention.failing.count) == ("make", 2)
    assert attention.repeats == {"command": "make", "count": 2}
    assert attention.background == 1


def test_a_covered_subset_is_reported_as_truncated_not_as_the_whole():
    rows = [call(1, call_id="a"), call(2, call_id="b", second=1)]
    page = command_executions_page(build(rows, total=97))
    assert page.coverage.executions_total == 97
    assert page.coverage.executions_covered == 2
    assert page.coverage.truncated is True


def test_a_result_without_a_covered_call_invents_no_command():
    rows = [result(1, call_id="not-covered")]
    page = command_executions_page(build(rows))
    assert page.summary.total == 0
    assert page.executions == []


def test_a_launch_acknowledgement_is_not_completion():
    """A background call whose result only started the session stays running."""
    rows = [
        call(1, call_id="c1", session="s1", command="npm run dev", background=True),
        result(2, call_id="c1", content="Command running in background", session="s1"),
    ]
    page = command_executions_page(build(rows, [job(state="running")]))
    execution = page.executions[0]
    assert execution.status == "running"
    assert execution.background is True
    assert execution.exit_code is None


def test_a_launch_acknowledgement_with_a_finished_turn_is_unknown():
    rows = [
        call(1, call_id="c1", session="s1", command="npm run dev", background=True),
        result(2, call_id="c1", content="started", session="s1"),
    ]
    page = command_executions_page(build(rows, [job(state="succeeded")]))
    assert page.executions[0].status == "unknown"


def test_a_poll_that_settles_a_background_session_completes_it():
    rows = [
        call(1, call_id="c1", session="s1", command="npm run dev", background=True),
        result(2, call_id="c1", content="started", session="s1"),
        poll(3, call_id="p1", session="s1"),
        result(4, call_id="p1", content="listening", exit_code=0, second=4),
    ]
    page = command_executions_page(build(rows, [job(state="succeeded")]))
    assert page.executions[0].status == "completed"
    assert page.executions[0].output_preview == "listening"


def test_a_structured_exit_code_and_interruption_are_read():
    rows = [
        call(1, call_id="a"),
        result(2, call_id="a", structured_output={"exitCode": 4}),
        call(3, call_id="b", second=3),
        result(4, call_id="b", structured_output={"interrupted": True}, second=4),
    ]
    page = command_executions_page(build(rows))
    by_id = {execution.id: execution for execution in page.executions}
    assert by_id["1:a"].status == "failed" and by_id["1:a"].exit_code == 4
    assert by_id["1:b"].status == "failed" and by_id["1:b"].tool_error is True


def test_a_structured_shell_id_joins_a_later_poll():
    rows = [
        call(1, call_id="c1", command="npm run dev", background=True),
        result(2, call_id="c1", content="started", structured_output={"shellId": "s1"}),
        poll(3, call_id="p1", session="s1"),
        result(4, call_id="p1", content="done", exit_code=0, second=4),
    ]
    page = command_executions_page(build(rows))
    assert page.summary.total == 1
    assert page.executions[0].status == "completed"


def test_a_zero_duration_is_zero_not_one_millisecond():
    rows = [call(1, duration_ms=0), result(2, exit_code=0)]
    page = command_executions_page(build(rows))
    assert page.executions[0].duration_ms == 0
    assert page.summary.cumulative_ms == 0
    assert page.summary.durations_known == 1


def test_cumulative_duration_is_absent_when_nothing_was_measured():
    # A call with no result has no recorded or derivable duration at all.
    rows = [call(1, call_id="a")]
    page = command_executions_page(build(rows))
    assert page.summary.total == 1
    assert page.summary.durations_known == 0
    assert page.summary.duration_basis == "none"
    assert page.summary.cumulative_ms == 0
    # The count says nothing was measured; the client renders it as unknown.
    assert page.summary.durations_missing == 1


def _launched(*rows: dict[str, Any], state: str = "succeeded", **fields: Any):
    """A command that goes on in the background as task ``b1``, then ``rows``."""
    launch = [
        call(1, command="sleep 9", background=True, duration_ms=40, **fields),
        result(2, content="Running", structured_output={"backgroundTaskId": "b1"}, **fields),
    ]
    page = command_executions_page(build([*launch, *rows], [job(state=state), job("j2", 2)]))
    [execution] = page.executions
    return execution, page.summary


def _task_end(event_id: int, status: str, *, second: int = 9, **fields: Any) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "attempt_id": 1,
        "job_id": "j1",
        "event_type": "lifecycle",
        "seq": event_id,
        "at": T0 + timedelta(seconds=second),
        "tool_use_id": "c1",
        "session_id": "b1",
        "status": status,
        **fields,
    }


@pytest.mark.parametrize(
    ("recorded", "status", "settled"),
    [
        ("completed", "completed", 1),
        ("failed", "failed", 1),
        ("stopped", "stopped", 0),
        ("killed", "stopped", 0),
    ],
)
def test_a_background_command_ends_as_its_task_does(recorded, status, settled):
    for event_id in (3, 0):  # The end can be recorded before the call's result.
        execution, summary = _launched(_task_end(event_id, recorded))
        assert (execution.status, execution.background) == (status, True)
        assert (execution.duration_ms, execution.duration_basis) == (9_000, "events")
        assert (summary.settled, summary.unknown, summary.running) == (settled, 0, 0)


def test_a_background_commands_duration_is_never_that_of_its_launch():
    for state, status in (("running", "running"), ("succeeded", "unknown")):
        execution, summary = _launched(state=state)
        assert (execution.status, execution.duration_ms) == (status, None)
        assert summary.durations_missing == 1


def test_an_end_recorded_in_the_next_turn_does_not_say_when_the_command_ended():
    execution, _ = _launched(_task_end(9, "completed", attempt_id=2, job_id="j2", second=900))
    assert (execution.status, execution.duration_ms) == ("completed", None)
    # Another task, whose call has the same id.
    other = _task_end(9, "completed", attempt_id=2, job_id="j2", session_id="b2")
    assert _launched(other)[0].status == "unknown"


def test_the_end_of_a_command_the_agent_waited_for_changes_nothing():
    rows = [
        call(1, duration_ms=40),
        result(2, is_error=True, content="Exit code 3\nout"),
        _task_end(3, "completed"),
    ]
    [execution] = command_executions_page(build(rows)).executions
    assert (execution.status, execution.exit_code, execution.duration_ms) == ("failed", 3, 40)


@pytest.mark.parametrize(
    ("tool", "answer", "status"),
    [
        ("TaskStop", {}, "stopped"),
        ("KillShell", {}, "stopped"),
        # The stop or the read failed, not the command.
        ("TaskStop", {"is_error": True}, "unknown"),
        ("TaskOutput", {"is_error": True}, "unknown"),
        ("TaskOutput", {"structured_output": {"task_status": "completed"}}, "completed"),
        ("TaskOutput", {"structured_output": {"task_status": "failed"}}, "failed"),
        ("TaskOutput", {"structured_output": {"task_status": "running"}}, "unknown"),
    ],
)
def test_a_stop_or_a_read_of_the_task_ends_the_command(tool, answer, status):
    asked = {**poll(3, call_id="p1", session="b1"), "tool_name": tool}
    execution, _ = _launched(asked, result(4, call_id="p1", second=5, **answer))
    assert execution.status == status
    # A read says that the task has ended, not when.
    assert execution.duration_ms == (5_000 if status == "stopped" else None)
    if tool != "TaskOutput":
        assert execution.output_preview == "Running", "a stop's answer is not the command's"


def test_a_failed_poll_of_another_runtimes_session_is_the_commands_failure():
    rows = [
        call(1, session="s1", tool="exec_command"),
        {**poll(2, call_id="p1", session="s1"), "tool_name": "write_stdin"},
        result(3, call_id="p1", is_error=True, exit_code=2),
    ]
    [execution] = command_executions_page(build(rows, [job(runtime="codex")])).executions
    assert (execution.status, execution.exit_code) == ("failed", 2)


@pytest.mark.parametrize(
    ("runtime", "content", "tail", "is_error", "code"),
    [
        ("claude-code", "Exit code 3\nout", None, True, 3),
        ("claude-code", "Exit code 127", None, True, 127),
        ("claude-code", "Exit code 3\nout", None, False, None),
        ("claude-code", "said: Exit code 3", None, True, None),
        ("pi", "", 'out\\n\\nCommand exited with code 3"}]', True, 3),
        ("pi", "", "out\n\nCommand exited with code 3", True, 3),
        ("pi", "", "Command exited with code 3, it said", True, None),
        ("opencode", "Exit code 3\nout", "Command exited with code 3", True, None),
    ],
)
def test_the_exit_code_a_failed_result_states_is_read(runtime, content, tail, is_error, code):
    answer = {**result(2, content=content, is_error=is_error), "content_tail": tail}
    [execution] = command_executions_page(
        build([call(1), answer], [job(runtime=runtime)])
    ).executions
    assert execution.exit_code == code
    assert execution.status == ("failed" if is_error else "completed")
