"""The commands of a conversation: what ran, how it ended, and what stands out among them."""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.context.command_program import parse_program
from cloud_agent.domain.cursors import cursor_scope, page_of

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from cloud_agent.domain.tool_calls import (
        CallOutput,
        CommandCall,
        ConversationCalls,
        ToolCall,
    )

CommandFilter = Literal["all", "failed", "slow", "background"]
CommandSort = Literal["latest", "slowest"]
#: ``left_running``: the turn ended and its background work went on. ``unknown``: the attempt was
#: over before the call returned.
CommandStatus = Literal["running", "completed", "failed", "stopped", "left_running", "unknown"]

#: "Slow" from this many milliseconds, as in bowenliang123/dsh-context (Apache-2.0).
SLOW_COMMAND_MS: Final = 10_000
#: Characters of a command that are kept, parsed and searched.
MAX_COMMAND_CHARS: Final = 8_000
#: Characters of an output that come with its row.
MAX_OUTPUT_PREVIEW: Final = 2_000
#: The newest commands that one read covers.
MAX_COMMAND_EXECUTIONS: Final = 2_000
MAX_PROGRAMS: Final = 200
MAX_COMMAND_PAGE: Final = 200
DEFAULT_COMMAND_PAGE: Final = 50
MAX_COMMAND_SEARCH: Final = 200
#: Characters of the most repeated command that are sent.
_REPEATED_CHARS: Final = 500


class _Sent(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CommandExecution(_Sent):
    """One command. What is not known of it is null."""

    span_id: str
    job_id: str
    turn_no: int
    attempt_no: int
    command: str
    command_truncated: bool
    cwd: str | None
    program: str
    status: CommandStatus
    exit_code: int | None
    background: bool
    #: A retry replaced the attempt it ran in.
    superseded: bool
    at: datetime | None
    #: Until its work ended, also when the call returned before that.
    duration_ms: int | None
    #: The sandbox measured the time. Otherwise it is the time between the reports of its start and
    #: its end.
    duration_measured: bool
    output_preview: str
    output_chars: int
    output_truncated: bool


class CommandSummary(_Sent):
    """Totals of all commands that were read, whatever the filters."""

    total: int
    #: Those that completed or failed.
    settled: int
    failed: int
    #: Null when none settled.
    failure_rate: float | None = Field(ge=0, le=1)
    cumulative_ms: int
    durations_known: int
    durations_missing: int
    background: int


class CommandCounts(_Sent):
    """How many commands each filter shows, under the search and the chosen program."""

    all: int
    failed: int
    slow: int
    background: int


class CommandCoverage(_Sent):
    """Which commands of the conversation were read."""

    executions_total: int
    executions_covered: int
    truncated: bool
    #: Turns copied from the conversation this one was forked from, whose commands are there.
    copied_jobs_excluded: int


class CommandProgram(_Sent):
    """A program, and its share of the commands that were read."""

    name: str
    count: int
    share: float = Field(ge=0, le=1)


class SlowestCommand(_Sent):
    """The slow command that took longest."""

    command: str
    duration_ms: int


class FailingProgram(_Sent):
    """The program whose commands failed most often."""

    name: str
    count: int


class RepeatedCommand(_Sent):
    """The command that ran most often, if more than once."""

    command: str
    count: int


class CommandAttention(_Sent):
    """What stands out among the commands that the filters leave."""

    slowest: SlowestCommand | None
    failing: FailingProgram | None
    repeats: RepeatedCommand | None
    background: int


class CommandPage(_Sent):
    """How many commands the filters leave, and the cursor of the next page."""

    total: int
    next_cursor: str | None


class CommandExecutions(_Sent):
    """One page of a conversation's commands, with what all of them add up to."""

    generated_at: datetime
    slow_cutoff_ms: int = SLOW_COMMAND_MS
    summary: CommandSummary
    coverage: CommandCoverage
    counts: CommandCounts
    attention: CommandAttention
    programs: list[CommandProgram]
    executions: list[CommandExecution]
    page: CommandPage
    program: str | None


@dataclass(frozen=True, slots=True)
class _Command:
    """A command with what is read of its text and its span."""

    told: CommandCall
    program: str
    status: CommandStatus

    @property
    def duration_ms(self) -> int | None:
        return self.told.call.span.duration_ms

    @property
    def slow(self) -> bool:
        return self.duration_ms is not None and self.duration_ms >= SLOW_COMMAND_MS

    def says(self, words: str) -> bool:
        """Whether the command, its directory or its program has ``words``, in lower case."""
        return any(
            words in text.lower() for text in (self.told.command, self.told.cwd or "", self.program)
        )


#: How a command ended, by the state of its span or of what told of its end.
_ENDED: Final[dict[str, CommandStatus]] = {
    "done": "completed",
    "failed": "failed",
    "stopped": "stopped",
}
_FILTERS: Final[dict[CommandFilter, Callable[[_Command], bool]]] = {
    "all": lambda _: True,
    "failed": lambda command: command.status == "failed",
    "slow": lambda command: command.slow,
    "background": lambda command: command.told.background,
}


def _latest(command: _Command) -> tuple[int, ...]:
    return command.told.call.place


def _slowest(command: _Command) -> tuple[int, ...]:
    """The commands whose time is not known come last."""
    length = command.duration_ms
    return (1 if length is None else -length, *command.told.call.place)


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandQuery:
    """Which commands to show, and in which order."""

    filter: CommandFilter = "all"
    sort: CommandSort = "latest"
    q: str = ""
    program: str | None = None
    cursor: str | None = None
    limit: int = DEFAULT_COMMAND_PAGE


class CommandCalls(Protocol):
    """Where the commands of a conversation are read (``storage.repositories.tool_calls``)."""

    async def commands(
        self, job_id: str, *, user_id: str, limit: int, chars: int
    ) -> ConversationCalls[CommandCall] | None:
        """The newest ``limit`` calls that ran a command, each with ``chars`` of the command."""
        ...

    async def outputs(
        self, calls: Sequence[ToolCall], *, user_id: str, chars: int
    ) -> list[CallOutput]:
        """What each of ``calls`` gave back, up to ``chars`` of it."""
        ...


async def read_command_executions(
    calls: CommandCalls, job_id: str, *, user_id: str, query: CommandQuery
) -> CommandExecutions | None:
    """A page of the commands of the owner's conversation, or None if it is not theirs.

    Raises:
        ValueError: the cursor is malformed or belongs to another list.
    """
    read = await calls.commands(
        job_id, user_id=user_id, limit=MAX_COMMAND_EXECUTIONS, chars=MAX_COMMAND_CHARS
    )
    if read is None:
        return None
    # Parsing thousands of commands takes a while.
    view, page = await asyncio.to_thread(_view, job_id, read, query)
    outputs = await calls.outputs(
        [command.told.call for command in page], user_id=user_id, chars=MAX_OUTPUT_PREVIEW
    )
    view.executions = list(map(_execution, page, outputs))
    return view


def _view(
    job_id: str, read: ConversationCalls[CommandCall], query: CommandQuery
) -> tuple[CommandExecutions, list[_Command]]:
    """All but the page's own rows, and the commands of the page."""
    commands = [_Command(told, parse_program(told.command), _status(told)) for told in read.calls]
    words = query.q.strip().lower()
    narrowed = [
        command
        for command in commands
        if command.says(words) and query.program in (None, command.program)
    ]
    shown = [command for command in narrowed if _FILTERS[query.filter](command)]
    page, next_cursor = page_of(
        shown,
        place=_slowest if query.sort == "slowest" else _latest,
        cursor=query.cursor,
        limit=query.limit,
        scope=cursor_scope(["commands", job_id, query.filter, query.sort, words, query.program]),
    )
    programs = Counter(command.program for command in commands)
    return CommandExecutions(
        generated_at=datetime.now(UTC),
        summary=_summary(commands),
        coverage=CommandCoverage(
            executions_total=read.total,
            executions_covered=len(commands),
            truncated=read.total > len(commands),
            copied_jobs_excluded=read.copied_turns,
        ),
        counts=CommandCounts(
            **{name: sum(map(shows, narrowed)) for name, shows in _FILTERS.items()}
        ),
        attention=_attention(shown),
        programs=[
            CommandProgram(name=name, count=count, share=count / len(commands))
            for name, count in sorted(programs.items(), key=lambda item: (-item[1], item[0]))
        ][:MAX_PROGRAMS],
        executions=[],
        page=CommandPage(total=len(shown), next_cursor=next_cursor),
        program=query.program,
    ), page


def _status(told: CommandCall) -> CommandStatus:
    call = told.call
    state = told.ended_later or call.span.state
    if state != "open":
        return _ENDED[state]
    if call.attempt_status == "running":
        return "running"
    left = call.attempt_status == "finished" and "returned_ms" in call.span.facts
    return "left_running" if left else "unknown"


def _summary(commands: Sequence[_Command]) -> CommandSummary:
    states = Counter(command.status for command in commands)
    settled = states["completed"] + states["failed"]
    lengths = [command.duration_ms for command in commands if command.duration_ms is not None]
    return CommandSummary(
        total=len(commands),
        settled=settled,
        failed=states["failed"],
        failure_rate=states["failed"] / settled if settled else None,
        cumulative_ms=sum(lengths),
        durations_known=len(lengths),
        durations_missing=len(commands) - len(lengths),
        background=sum(command.told.background for command in commands),
    )


def _attention(commands: Sequence[_Command]) -> CommandAttention:
    slowest = min(commands, key=_slowest, default=None)
    failing = _most(command.program for command in commands if command.status == "failed")
    repeated = _most(command.told.command for command in commands)
    return CommandAttention(
        slowest=SlowestCommand(command=slowest.told.command, duration_ms=slowest.duration_ms or 0)
        if slowest and slowest.slow
        else None,
        failing=FailingProgram(name=failing[0], count=failing[1]) if failing else None,
        repeats=RepeatedCommand(command=repeated[0][:_REPEATED_CHARS], count=repeated[1])
        if repeated and repeated[1] > 1
        else None,
        background=sum(command.told.background for command in commands),
    )


def _most(texts: Iterable[str]) -> tuple[str, int] | None:
    """The text that comes most often, and how often."""
    return max(Counter(texts).items(), key=lambda item: (item[1], item[0]), default=None)


def _execution(command: _Command, output: CallOutput) -> CommandExecution:
    told, call = command.told, command.told.call
    return CommandExecution(
        span_id=call.span_id,
        job_id=call.job_id,
        turn_no=call.turn_no,
        attempt_no=call.attempt_no,
        command=told.command,
        command_truncated=told.command_chars > len(told.command),
        cwd=told.cwd,
        program=command.program,
        status=command.status,
        exit_code=call.span.facts.get("exit_code"),
        background=told.background,
        superseded=call.superseded,
        at=call.span.started_at,
        duration_ms=command.duration_ms,
        duration_measured=call.span.clock == "exact",
        output_preview=output.text,
        output_chars=output.chars,
        output_truncated=output.chars > len(output.text),
    )
