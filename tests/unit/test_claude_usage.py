"""What a Claude turn is counted for: every call it made, once, and never more.

The records are shaped as Claude Code 2.1.337 writes them: ``usage`` covers the main
conversation's calls since the prompt, ``modelUsage`` every call of the native session so far.
``tests/external/test_claude_usage_totals.py`` holds the same against the real CLI.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.model_urls import connection_url
from tests.support.usage import reported_tokens
from tests.unit.test_claude_turn_settlement import (
    _INIT,
    _INTERRUPTED,
    _Background,
    _finished,
    _ResidentProcess,
    _running,
    _turn,
)

from cloud_agent.context.context_profile import ContextProfileAccumulator
from cloud_agent.domain.execution import ReportedEvent
from cloud_agent_host.cli_connection import EMPTY_RUNTIME_MCP_CONFIG
from cloud_agent_host.drivers import LaunchContext
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.runtimes.live import driver_for

#: Uncached input, cache reads, cache writes and output.
type Counts = tuple[int, int, int, int]

_USAGE = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "output_tokens",
)
_MODEL_USAGE = (
    "inputTokens",
    "cacheReadInputTokens",
    "cacheCreationInputTokens",
    "outputTokens",
)
NOTIFIED = {"origin": {"kind": "task-notification"}}


def _plus(*counts: Counts) -> Counts:
    a, b, c, d = (sum(column) for column in zip(*counts, strict=True))
    return a, b, c, d


def _call(response_id: str, counts: Counts, *, owner: str | None = None) -> dict[str, Any]:
    """One model call's record; ``owner`` is the call that started the subagent it is of."""
    return {
        "type": "assistant",
        "parent_tool_use_id": owner,
        "message": {
            "id": response_id,
            "model": "m",
            "content": [{"type": "text", "text": f"answer {response_id}"}],
            "usage": dict(zip(_USAGE, counts, strict=True)),
        },
    }


def _result(usage: Counts, session: dict[str, Counts] | None, **fields: Any) -> dict[str, Any]:
    record = {
        "type": "result",
        "subtype": "success",
        "usage": dict(zip(_USAGE, usage, strict=True)),
        **fields,
    }
    if session is not None:
        record["modelUsage"] = {
            model: dict(zip(_MODEL_USAGE, counts, strict=True)) for model, counts in session.items()
        }
    return record


class _Chat:
    """A chat on one resident process; each turn is stored as an attempt of its own."""

    def __init__(self, tmp_path, *, resumes: str | None = None) -> None:
        self.process = _ResidentProcess()
        context = LaunchContext(
            workdir="/w",
            model_base_url=connection_url("claude-code"),
            credential="agr",
            mcp_config=EMPTY_RUNTIME_MCP_CONFIG,
            state_dir=str(tmp_path),
            spawn_live=lambda _argv, _env: self.process,
        )
        driver = driver_for(ClaudeCodeRuntime())
        self.session = (
            driver.launch_resident_live(context, session_id=resumes)
            if resumes
            else driver.launch_live(context)
        )
        self.events: list[dict[str, Any]] = []
        self.attempts = 0

    def turn(
        self, *records: dict[str, Any], late: dict[str, Any] | None = None, stopped: bool = False
    ) -> Counts:
        """What a turn is counted for that reads ``records``, stopped at its result if asked.

        ``late`` is a result of the turn before, which comes ahead of this turn's own query.
        """
        self.attempts += 1
        attempt = self.attempts
        turn = _turn(SimpleNamespace(session=self.session), "go")
        self.process.emit(*([late] if late else []), _INIT, *records)

        def read() -> None:
            for event in turn.iter_events():
                self.events.append(
                    {
                        "job_id": "job",
                        "attempt_id": attempt,
                        "seq": len(self.events) + 1,
                        "event_type": event.event_type,
                        "payload": dict(event.payload),
                    }
                )
                if (
                    stopped
                    and event.payload.get("usage_scope") == "attempt"
                    and event.payload.get("usage")
                ):
                    turn.interrupt()
                    self.process.emit(_INTERRUPTED)

        _Background(read).result()
        return self.counted(attempt)

    def counted(self, attempt: int) -> Counts:
        tokens = reported_tokens(
            "claude-code",
            [
                ReportedEvent(event["event_type"], event["payload"])
                for event in self.events
                if event["attempt_id"] == attempt
            ],
        )
        return (
            tokens.input_tokens or 0,
            tokens.cache_read_tokens or 0,
            tokens.cache_write_tokens or 0,
            tokens.output_tokens or 0,
        )


@pytest.fixture
def chat(tmp_path):
    chats: list[_Chat] = []

    def start(**kwargs: Any) -> _Chat:
        chats.append(_Chat(tmp_path, **kwargs))
        return chats[-1]

    yield start
    for made in chats:
        made.session.close()


MAIN: Counts = (300, 30, 11, 16)
AGENT: Counts = (5000, 300, 40, 500)
LATER: Counts = (200, 20, 6, 9)


def test_a_subagents_calls_count_toward_the_turn(chat):
    session = _plus(MAIN, AGENT)
    assert chat().turn(
        _call("sub_1", (5000, 300, 40, 1), owner="toolu_1"),
        _call("msg_1", MAIN),
        _result(MAIN, {"m": session}),
    ) == _plus(MAIN, AGENT)


def test_a_compaction_the_user_asked_for_counts_its_call(chat):
    assert chat().turn(_result((0, 0, 0, 0), {"m": AGENT})) == AGENT


def test_each_turn_of_a_process_counts_only_what_it_spent(chat):
    talk = chat()
    talk.turn(_call("msg_1", MAIN), _result(MAIN, {"m": MAIN}))
    second = talk.turn(_call("msg_2", LATER), _result(LATER, {"m": _plus(MAIN, LATER, AGENT)}))
    assert second == _plus(LATER, AGENT)


def test_another_model_in_the_middle_of_a_chat(chat):
    """Each model has a total of its own, and one that is not used again keeps it."""
    talk = chat()
    talk.turn(_call("msg_1", MAIN), _result(MAIN, {"small": MAIN}))
    second = talk.turn(_call("msg_2", LATER), _result(LATER, {"small": MAIN, "large": LATER}))
    third = talk.turn(
        _call("msg_3", MAIN),
        _result(MAIN, {"small": _plus(MAIN, AGENT), "large": _plus(LATER, MAIN)}),
    )
    assert (second, third) == (LATER, _plus(MAIN, AGENT))


@pytest.mark.parametrize("work", ["local_agent", "local_workflow"])
def test_a_turn_that_waits_for_background_work_counts_both_results(chat, work):
    talk = chat()
    counted = talk.turn(
        _running(("agent-1", work)),
        _call("msg_1", MAIN),
        _result(MAIN, {"m": MAIN}),
        _call("sub_1", (5000, 300, 40, 1), owner="toolu_1"),
        _running(),
        _finished("agent-1"),
        _INIT,
        _call("msg_2", LATER),
        _result(LATER, {"m": _plus(MAIN, AGENT, LATER)}, **NOTIFIED),
    )
    assert counted == _plus(MAIN, AGENT, LATER)


def test_the_calls_a_background_agent_makes_after_a_turn_count_in_the_next(chat):
    talk = chat()
    first = talk.turn(_call("msg_1", MAIN), _result(MAIN, {"m": MAIN}))
    second = talk.turn(
        _call("sub_1", (5000, 300, 40, 1), owner="toolu_1"),
        _call("msg_2", LATER),
        _result(LATER, {"m": _plus(MAIN, AGENT, LATER)}),
    )
    assert (first, second) == (MAIN, _plus(AGENT, LATER))


def test_a_stopped_turn_and_the_one_after_it(chat):
    """Claude's result of a stopped turn leaves the call it broke off out of ``usage``."""
    talk = chat()
    broken = (200, 20, 6, 4)
    stopped = talk.turn(
        _call("msg_1", MAIN),
        _call("msg_2", (200, 20, 6, 1)),
        _result(MAIN, {"m": _plus(MAIN, broken)}, subtype="error_during_execution", is_error=True),
    )
    after = talk.turn(_call("msg_3", LATER), _result(LATER, {"m": _plus(MAIN, broken, LATER)}))
    assert (stopped, after) == (_plus(MAIN, broken), LATER)


def test_calls_counted_by_their_own_records_are_not_counted_again_by_the_next_result(chat):
    """The turn is stopped after its result, with no other result to follow the agent's calls."""
    talk = chat()
    stopped = talk.turn(
        _running(("bash-1", "local_bash")),
        _finished("bash-1"),
        _running(),
        _call("msg_1", MAIN),
        _result(MAIN, {"m": MAIN}),
        _call("msg_2", AGENT),
        stopped=True,
    )
    assert stopped == _plus(MAIN, AGENT)
    after = talk.turn(_call("msg_3", LATER), _result(LATER, {"m": _plus(MAIN, AGENT, LATER)}))
    assert after == LATER
    # The total is known again from here.
    third = talk.turn(_result((0, 0, 0, 0), {"m": _plus(MAIN, AGENT, LATER, MAIN)}))
    assert third == MAIN


REPORT: Counts = (3000, 50, 8, 21)
#: The call a Stop broke off: in the totals, with no record of its own.
CUT: Counts = (100, 1, 1, 1)


def _stopped_in_a_report(talk: _Chat, before: Counts = (0, 0, 0, 0)) -> dict[str, Any]:
    """Stop a turn while Claude reports on a finished task; the report's result is yet to come."""
    counted = talk.turn(
        _running(("bash-1", "local_bash")),
        _finished("bash-1"),
        _running(),
        _call("msg_1", MAIN),
        _result(MAIN, {"m": _plus(before, MAIN)}),
        _INIT,
        _call("msg_2", REPORT),
        stopped=True,
    )
    assert counted == _plus(MAIN, REPORT)
    return _result(
        REPORT,
        {"m": _plus(before, MAIN, REPORT, CUT)},
        subtype="error_during_execution",
        is_error=True,
        **NOTIFIED,
    )


def test_the_late_result_of_a_stopped_report_counts_nothing_again(chat):
    talk = chat()
    late = _stopped_in_a_report(talk)
    spent = _plus(MAIN, REPORT, CUT, LATER, AGENT)
    # The late result says how far the totals had come.
    second = talk.turn(_call("msg_3", LATER), _result(LATER, {"m": spent}), late=late)
    third = talk.turn(_call("msg_4", MAIN), _result(MAIN, {"m": _plus(spent, MAIN)}))
    assert (second, third) == (_plus(LATER, AGENT), MAIN)


def test_two_stopped_reports_in_a_row(chat):
    talk = chat()
    late = _stopped_in_a_report(talk)
    spent = _plus(MAIN, REPORT, CUT)
    second = talk.turn(
        _running(("bash-2", "local_bash")),
        _finished("bash-2"),
        _running(),
        _call("msg_3", MAIN),
        _result(MAIN, {"m": _plus(spent, MAIN)}),
        _INIT,
        _call("msg_4", REPORT),
        late=late,
        stopped=True,
    )
    assert second == _plus(MAIN, REPORT)
    spent = _plus(spent, MAIN, REPORT, CUT)
    late = _result(
        REPORT, {"m": spent}, subtype="error_during_execution", is_error=True, **NOTIFIED
    )
    third = talk.turn(_call("msg_5", LATER), _result(LATER, {"m": _plus(spent, LATER)}), late=late)
    assert third == LATER


@pytest.mark.parametrize("process", ["the-same", "another"])
def test_a_stopped_report_whose_result_no_turn_reads(chat, process):
    """It came between two turns, or the process ended before it."""
    talk = chat()
    _stopped_in_a_report(talk)
    if process == "another":
        talk = chat(resumes="ses-1")
    spent = _plus(MAIN, REPORT, CUT, LATER)
    after = talk.turn(_call("msg_3", LATER), _result(LATER, {"m": spent}))
    # The total is known again from here.
    third = talk.turn(_result((0, 0, 0, 0), {"m": _plus(spent, AGENT)}))
    assert (after, third) == (LATER, AGENT)


def test_two_attempts_of_one_turn_each_count_their_own_calls(chat):
    """The first dies before its result; the second is a new process that resumes the session."""
    first = chat()
    first.process.emit(_INIT, _call("msg_1", MAIN))
    turn = _turn(SimpleNamespace(session=first.session), "go")
    first.process.kill()
    first.events = [
        {
            "job_id": "job",
            "attempt_id": 1,
            "seq": seq,
            "event_type": event.event_type,
            "payload": dict(event.payload),
        }
        for seq, event in enumerate(_Background(lambda: list(turn.iter_events())).result())
    ]
    assert first.counted(1) == MAIN
    second = chat(resumes="ses-1").turn(
        _call("msg_2", LATER), _result(LATER, {"m": _plus(MAIN, LATER)})
    )
    assert second == LATER


@pytest.mark.parametrize(
    ("session", "native_id"),
    [
        ({"m": _plus(MAIN, AGENT)}, {}),
        ({"m": _plus(MAIN, AGENT)}, {"uuid": "r-1"}),
        (None, {"uuid": "r-1"}),
    ],
    ids=["totals", "totals-and-id", "id"],
)
def test_a_result_written_twice_counts_once(chat, session, native_id):
    result = _result(MAIN, session, **native_id)
    counted = chat().turn(
        _running(("agent-1", "local_agent")), _call("msg_1", MAIN), result, _running(), result
    )
    assert counted == (_plus(MAIN, AGENT) if session else MAIN)


@pytest.mark.parametrize(
    "before",
    [
        pytest.param(_plus(MAIN, AGENT, AGENT), id="the-earlier-processes-total"),
        # As after a restore from which Claude's own totals are missing.
        pytest.param((0, 0, 0, 0), id="no-earlier-total"),
    ],
)
def test_the_first_result_of_a_resumed_session_counts_its_usage(chat, before):
    """Claude carries its totals over from processes this one did not see."""
    talk = chat(resumes="ses-1")
    first = talk.turn(_call("msg_1", MAIN), _result(MAIN, {"m": _plus(before, MAIN)}))
    second = talk.turn(
        _call("msg_2", LATER), _result(LATER, {"m": _plus(before, MAIN, LATER, AGENT)})
    )
    assert (first, second) == (MAIN, _plus(LATER, AGENT))


_WITHOUT_CACHE_WRITES = {"inputTokens": 1, "cacheReadInputTokens": 1, "outputTokens": 1}


@pytest.mark.parametrize(
    "reported",
    [
        pytest.param(None, id="missing"),
        pytest.param({}, id="empty"),
        pytest.param([1], id="not-an-object"),
        pytest.param({"m": 7}, id="a-model-that-is-not-an-object"),
        pytest.param({"m": _WITHOUT_CACHE_WRITES}, id="a-counter-short"),
        pytest.param(
            {"m": {**_WITHOUT_CACHE_WRITES, "cacheCreationInputTokens": -5}},
            id="a-negative-counter",
        ),
    ],
)
def test_a_version_without_readable_totals_counts_its_usage(chat, reported):
    talk = chat()
    first = talk.turn(_call("msg_1", MAIN), _result(MAIN, None, modelUsage=reported))
    # Whatever is in the first total that can be read, part of it is counted already.
    second = talk.turn(_call("msg_2", LATER), _result(LATER, {"m": _plus(MAIN, AGENT, LATER)}))
    assert (first, second) == (MAIN, LATER)


def test_totals_that_started_again_count_the_usage(chat):
    talk = chat()
    talk.turn(_call("msg_1", MAIN), _result(MAIN, {"m": _plus(MAIN, AGENT)}))
    second = talk.turn(_call("msg_2", LATER), _result(LATER, {"m": LATER}))
    third = talk.turn(_call("msg_3", MAIN), _result(MAIN, {"m": _plus(LATER, MAIN, AGENT)}))
    assert (second, third) == (LATER, _plus(MAIN, AGENT))


def test_a_turn_that_ended_before_its_first_call_keeps_the_totals(chat):
    talk = chat()
    assert talk.turn(_result((0, 0, 0, 0), {})) == (0, 0, 0, 0)
    second = talk.turn(_call("msg_1", MAIN), _result(MAIN, {"m": _plus(MAIN, AGENT)}))
    assert second == _plus(MAIN, AGENT)


def _costs(talk: _Chat) -> list[float | None]:
    """The cost each result of the chat was stored with."""
    return [
        event["payload"]["reported_cost_usd"]
        for event in talk.events
        if event["payload"].get("phase") == "result"
    ]


def _failed(usage: Counts, session: dict[str, Counts], **fields: Any) -> dict[str, Any]:
    return _result(usage, session, subtype="error_during_execution", is_error=True, **fields)


def test_each_turn_of_a_process_reports_only_its_own_cost(chat):
    """``total_cost_usd`` adds up over the process, as ``modelUsage`` does."""
    talk = chat()
    talk.turn(_result(MAIN, {"m": MAIN}, total_cost_usd=0.0568))
    talk.turn(_result(LATER, {"m": _plus(MAIN, LATER)}, total_cost_usd=0.0953))
    # A failed turn's event has no cost, but the total went on.
    talk.turn(_failed(MAIN, {"m": _plus(MAIN, LATER, MAIN)}, total_cost_usd=0.1))
    talk.turn(_result(MAIN, {"m": _plus(MAIN, LATER, MAIN, MAIN)}, total_cost_usd=0.1189))
    assert _costs(talk) == [0.0568, 0.0385, 0.0189]


def test_a_cost_with_no_known_start_is_not_reported(chat):
    talk = chat(resumes="ses-1")
    talk.turn(_result((0, 0, 0, 0), {}, total_cost_usd=0))  # Ended before its first call.
    talk.turn(_result(MAIN, {"m": _plus(AGENT, MAIN)}, total_cost_usd=2.5))
    talk.turn(_result(LATER, {"m": _plus(AGENT, MAIN, LATER)}, total_cost_usd=2.75))
    # The totals started again.
    talk.turn(_result(MAIN, {"m": MAIN}, total_cost_usd=0.25))
    talk.turn(_result(LATER, {"m": _plus(MAIN, LATER)}))
    talk.turn(_result(MAIN, {"m": _plus(MAIN, LATER, MAIN)}, total_cost_usd=0.75))
    assert _costs(talk) == [0, None, 0.25, None, None, None]


def test_the_late_result_of_a_stopped_report_gives_its_cost_to_no_turn(chat):
    talk = chat()
    late = _stopped_in_a_report(talk) | {
        "subtype": "success",
        "is_error": False,
        "total_cost_usd": 0.5,
    }
    spent = _plus(MAIN, REPORT, CUT, LATER)
    talk.turn(_call("msg_3", LATER), _result(LATER, {"m": spent}, total_cost_usd=0.75), late=late)
    assert _costs(talk)[-2:] == [None, 0.25]


def test_the_context_view_reads_nothing_from_a_results_usage(chat):
    talk = chat()
    talk.turn(
        _call("sub_1", AGENT, owner="toolu_1"),
        _call("msg_1", MAIN),
        _result(MAIN, {"m": _plus(MAIN, AGENT)}),
    )
    (result,) = (e["payload"] for e in talk.events if e["payload"].get("usage_scope") == "attempt")
    assert result["usage"]["input_tokens"] == MAIN[0] + AGENT[0]

    def profile(results: dict[str, Any]) -> dict[str, Any]:
        reducer = ContextProfileAccumulator(attempt_id=1, job_id="job")
        reducer.extend(
            {**event, "payload": {**event["payload"], **results}}
            if event["payload"].get("usage_scope") == "attempt"
            else event
            for event in talk.events
        )
        return reducer.finish()

    as_claude_wrote_it = {"usage": dict(zip(_USAGE, MAIN, strict=True))}
    assert profile({}) == profile(as_claude_wrote_it) == profile({"usage": None})
