"""The commands page: how each command ended, what they add up to, and its pages."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.tool_calls import NOON, OWNER

from cloud_agent.context.command_executions import (
    MAX_COMMAND_EXECUTIONS,
    SLOW_COMMAND_MS,
    CommandQuery,
    read_command_executions,
)
from cloud_agent.domain.tool_calls import CallOutput, CommandCall, ConversationCalls, ToolCall
from cloud_agent_shared.trajectory.spans import Span

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.context.command_executions import CommandExecutions

pytestmark = pytest.mark.asyncio


def ran(
    command: str,
    state: str = "done",
    ms: int | None = 1000,
    *,
    attempt: str = "finished",
    facts: dict[str, Any] | None = None,
    **more: Any,
) -> CommandCall:
    """A command. :func:`page` gives it its place among the others."""
    span = Span(
        no=1,
        kind="tool",
        name="Bash",
        state=state,
        started_at=NOON,
        duration_ms=ms,
        facts=facts or {},
    )
    call = ToolCall(
        job_id="ajob_1", turn_no=1, attempt_id=7, attempt_no=1, attempt_status=attempt, span=span
    )
    told = {"command_chars": len(command), "cwd": None, "background": False}
    return CommandCall(call=call, command=command, **told | more)


class _Calls:
    """The ``ToolCalls`` of one conversation, whose commands are given the oldest first."""

    def __init__(self, commands: Sequence[CommandCall], *, older: int = 0) -> None:
        for no, told in enumerate(commands, start=1):
            object.__setattr__(told.call.span, "no", no)
            object.__setattr__(told.call.span, "opened", no)
        self.read = ConversationCalls(
            turns=1,
            copied_turns=2,
            attempts=1,
            total=len(commands) + older,
            calls=list(reversed(commands)),
        )
        self.asked: list[int] = []

    async def commands(self, job_id: str, *, user_id: str, limit: int, chars: int) -> Any:
        assert limit == MAX_COMMAND_EXECUTIONS
        return self.read if (job_id, user_id) == ("ajob_1", OWNER) else None

    async def outputs(self, calls: Sequence[ToolCall], *, user_id: str, chars: int) -> Any:
        self.asked = [call.span.no for call in calls]
        return [CallOutput(text=f"output of {no}"[:chars], chars=50) for no in self.asked]


async def page(*commands: CommandCall, older: int = 0, **query: Any) -> CommandExecutions:
    read = await read_command_executions(
        _Calls(commands, older=older), "ajob_1", user_id=OWNER, query=CommandQuery(**query)
    )
    assert read is not None
    return read


@pytest.mark.parametrize(
    ("command", "status"),
    [
        (ran("make"), "completed"),
        (ran("make", "failed", facts={"exit_code": 2}), "failed"),
        (ran("make", "stopped"), "stopped"),
        (ran("make", "open", None, attempt="running"), "running"),
        # The attempt was over before the call returned.
        (ran("make", "open", None), "unknown"),
        (ran("make", "open", None, attempt="superseded"), "unknown"),
        # A background command goes on while the turn does, and can be left running after it.
        (ran("make", "open", None, attempt="running", facts={"returned_ms": 5}), "running"),
        (ran("make", "open", None, facts={"returned_ms": 5}), "left_running"),
        (ran("make", "open", None, facts={"returned_ms": 5}, ended_later="done"), "completed"),
        (ran("make", "open", None, facts={"returned_ms": 5}, ended_later="failed"), "failed"),
        (ran("make", "open", None, attempt="superseded", facts={"returned_ms": 5}), "unknown"),
    ],
)
async def test_how_a_command_ended(command, status):
    read = await page(command)
    [execution] = read.executions
    assert execution.status == status
    assert execution.exit_code == command.call.span.facts.get("exit_code")
    settled = status in ("completed", "failed")
    assert (read.summary.settled, read.summary.failed) == (settled, status == "failed")
    assert read.summary.failure_rate == ((status == "failed") if settled else None)


async def test_a_row_says_where_it_ran_and_how_much_of_it_is_there():
    told = ran("npm test", ms=1200, attempt="superseded", command_chars=9000, cwd="/work")
    [row] = (await page(told)).executions
    assert (row.span_id, row.job_id, row.turn_no, row.attempt_no) == ("7:1", "ajob_1", 1, 1)
    assert (row.program, row.cwd, row.duration_ms, row.at) == ("npm", "/work", 1200, NOON)
    assert (row.command_truncated, row.superseded) == (True, True)
    assert (row.output_preview, row.output_chars, row.output_truncated) == ("output of 1", 50, True)


async def test_the_totals_leave_out_what_is_not_known():
    read = await page(
        ran("make", ms=0), ran("make", "failed", 2500), ran("make", "open", None, background=True)
    )
    summary = read.summary
    assert (summary.total, summary.settled, summary.failure_rate) == (3, 2, 0.5)
    assert (summary.cumulative_ms, summary.durations_known, summary.durations_missing) == (
        2500,
        2,
        1,
    )
    assert summary.background == 1


async def test_a_search_and_a_program_narrow_the_counts_and_the_list_but_not_the_totals():
    commands = [
        ran("git status", cwd="/work/One"),
        ran("git push", "failed", SLOW_COMMAND_MS),
        ran("npm test", "failed", SLOW_COMMAND_MS - 1, background=True),
    ]
    read = await page(*commands, program="git", filter="failed")
    assert [row.command for row in read.executions] == ["git push"]
    assert read.counts.model_dump() == {"all": 2, "failed": 1, "slow": 1, "background": 0}
    assert (read.summary.total, read.page.total) == (3, 1)
    assert [(one.name, one.count) for one in read.programs] == [("git", 2), ("npm", 1)]
    assert read.programs[0].share == pytest.approx(2 / 3)
    for words, found in ((" ONE ", ["git status"]), ("NPM", ["npm test"]), ("absent", [])):
        assert [row.command for row in (await page(*commands, q=words)).executions] == found


async def test_what_stands_out_is_of_the_commands_that_are_shown():
    commands = [
        ran("make", "failed", SLOW_COMMAND_MS + 5),
        ran("make", "failed", SLOW_COMMAND_MS + 9),
        ran("npm test", "failed", 5),
        ran("sleep 1", ms=None, background=True),
    ]
    attention = (await page(*commands)).attention
    assert attention.slowest is not None and attention.slowest.duration_ms == SLOW_COMMAND_MS + 9
    assert attention.failing is not None and attention.failing.model_dump() == {
        "name": "make",
        "count": 2,
    }
    assert attention.repeats is not None and attention.repeats.model_dump() == {
        "command": "make",
        "count": 2,
    }
    assert attention.background == 1
    quiet = (await page(*commands, program="npm")).attention
    assert (quiet.slowest, quiet.repeats, quiet.background) == (None, None, 0)


@pytest.mark.parametrize(
    ("sort", "order"), [("latest", [6, 5, 4, 3, 2, 1]), ("slowest", [6, 4, 2, 5, 3, 1])]
)
async def test_the_pages_have_every_command_once(sort, order):
    commands = [ran(f"echo {no}", ms=None if no % 2 else 100) for no in range(1, 7)]
    walked: list[str] = []
    cursor = None
    while True:
        read = await page(*commands, sort=sort, limit=4, cursor=cursor)
        walked += [row.command for row in read.executions]
        cursor = read.page.next_cursor
        if cursor is None:
            break
    assert walked == [f"echo {no}" for no in order]


async def test_a_cursor_of_other_filters_is_refused():
    commands = [ran("make", "failed"), ran("make", "failed")]
    cursor = (await page(*commands, limit=1)).page.next_cursor
    with pytest.raises(ValueError, match="cursor"):
        await page(*commands, limit=1, cursor=cursor, filter="failed")


async def test_only_the_outputs_of_the_page_are_read():
    calls = _Calls([ran("make") for _ in range(5)])
    await read_command_executions(calls, "ajob_1", user_id=OWNER, query=CommandQuery(limit=2))
    assert calls.asked == [5, 4]


async def test_older_commands_and_copied_turns_are_told_of():
    coverage = (await page(ran("make"), older=96)).coverage
    assert coverage.model_dump() == {
        "executions_total": 97,
        "executions_covered": 1,
        "truncated": True,
        "copied_jobs_excluded": 2,
    }


async def test_a_conversation_of_somebody_else_is_absent():
    asked = {"user_id": "somebody else", "query": CommandQuery()}
    assert await read_command_executions(_Calls([]), "ajob_1", **asked) is None
