"""Codex's own usage report, from the pinned app-server to the usage summary."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
from tests.unit.test_live_sessions import _LiveProcess, _protocol_context, _turn_lines

from cloud_agent.context.context_profile import ContextProfileAccumulator
from cloud_agent.domain.thread_stats import (
    AttemptStatsAccumulator,
    attempt_rollup_from_payload,
    attempt_rollup_payload,
)
from cloud_agent.usage.runtime_usage import summarize_runtime_job
from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes import CodexRuntime
from cloud_agent_host.runtimes.codex.app_server import LAST_TOTAL_SCRIPT
from cloud_agent_host.runtimes.live import driver_for

_SCHEMAS = Path(__file__).parents[1] / "fixtures" / "codex_app_server_0_145_0"


def _schema(name: str) -> jsonschema.Draft7Validator:
    return jsonschema.Draft7Validator(json.loads((_SCHEMAS / f"{name}.json").read_text()))


_USAGE_SCHEMA = _schema("ThreadTokenUsageUpdatedNotification")
_COMPLETED_SCHEMA = _schema("TurnCompletedNotification")


def _counts(inputs: int, cached: int, output: int, reasoning: int) -> dict[str, int]:
    """One ``TokenUsageBreakdown``: input includes cached input, output includes reasoning."""
    return {
        "inputTokens": inputs,
        "cachedInputTokens": cached,
        "cacheWriteInputTokens": 0,
        "outputTokens": output,
        "reasoningOutputTokens": reasoning,
        "totalTokens": inputs + output,
    }


def _usage(thread: str, turn: str, *, last: tuple, total: tuple) -> dict:
    params = {
        "threadId": thread,
        "turnId": turn,
        "tokenUsage": {
            "last": _counts(*last),
            "total": _counts(*total),
            "modelContextWindow": 200000,
        },
    }
    _USAGE_SCHEMA.validate(params)
    return {"method": "thread/tokenUsage/updated", "params": params}


def _completed(thread: str, turn: str) -> dict:
    params = {"threadId": thread, "turn": {"id": turn, "status": "completed", "items": []}}
    _COMPLETED_SCHEMA.validate(params)
    return {"method": "turn/completed", "params": params}


def _spawn(thread: str, child: str) -> dict:
    item = {
        "type": "collabAgentToolCall",
        "id": f"call-{child}",
        "tool": "spawnAgent",
        "receiverThreadIds": [child],
    }
    return {"method": "item/completed", "params": {"threadId": thread, "item": item}}


def _history(tmp_path, *totals: dict | None) -> Path:
    """A Codex history file: a ``token_count`` line for each total, among the chat's messages."""
    records = []
    for total in totals:
        info = total and {"total_token_usage": total, "last_token_usage": total}
        records += [
            {"type": "event_msg", "payload": {"type": "token_count", "info": info}},
            {"type": "response_item", "payload": {"text": '{"type":"token_count"}' * 9}},
        ]
    path = tmp_path / "rollout.jsonl"
    path.write_text("".join(json.dumps(record, separators=(",", ":")) + "\n" for record in records))
    return path


def _stored(inputs: int, cached: int, output: int, reasoning: int) -> dict[str, int]:
    """A thread's total as Codex writes it to its history file."""
    return {
        "input_tokens": inputs,
        "cached_input_tokens": cached,
        "cache_write_input_tokens": 0,
        "output_tokens": output,
        "reasoning_output_tokens": reasoning,
        "total_tokens": inputs + output,
    }


def _printed(history: Path) -> str:
    """What the script that Codex runs prints for ``history``."""
    argv = [sys.executable, "-I", "-c", LAST_TOTAL_SCRIPT, str(history)]
    return subprocess.run(argv, capture_output=True, text=True, check=True).stdout


def _session(
    tmp_path, *, resume: str | None = None, history: Path | None = None, answer: dict | None = None
):
    """A started session; ``answer`` is Codex's to the command that reads ``history``."""
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    thread = {"id": resume or "thread-a", "path": str(history) if history else None}
    lines = [
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": thread}},
    ]
    if history:
        ran = {"result": {"exitCode": 0, "stdout": _printed(history), "stderr": ""}}
        lines.append({"id": "last-total-3", **(answer or ran)})
    process.feed = _turn_lines(*lines)
    driver = driver_for(CodexRuntime())
    session = (
        driver.launch_resident_live(context, session_id=resume)
        if resume
        else driver.launch_live(context)
    )
    session.ensure_started(model="gpt", reasoning_effort=None)
    return process, session


def _run(process, session, turn_id: str, *lines: dict) -> list:
    request = len([line for line in process.sent if "id" in json.loads(line)]) + 1
    process.feed = _turn_lines({"id": f"turn-{request}", "result": {"turn": {"id": turn_id}}})
    turn = session.start_turn(TurnInput(prompt="go", model="gpt"))
    process.feed = _turn_lines(*lines)
    events = list(turn.iter_events())
    assert turn.wait().status == "completed"
    return events


def _summary(events: list, *, attempt_id: int = 1) -> dict:
    """The turn's usage as the usage pages compute it, through a stored rollup."""
    accumulator = AttemptStatsAccumulator(attempt_id=attempt_id, job_id="job")
    accumulator.extend(
        {
            "job_id": "job",
            "attempt_id": attempt_id,
            "seq": seq,
            "event_type": event.event_type,
            "created_at": None,
            "payload": event.payload,
        }
        for seq, event in enumerate(events, 1)
    )
    # Through the cache encoding, as a stored rollup is read back.
    rollup = attempt_rollup_from_payload(
        attempt_id=attempt_id,
        job_id="job",
        payload=json.loads(json.dumps(attempt_rollup_payload(accumulator.finish()))),
    )
    row = {
        "attempt_id": attempt_id,
        "attempt_no": 1,
        "saw_usage": rollup.saw_usage,
        "input_tokens": rollup.input_tokens,
        "output_tokens": rollup.output_tokens,
        "cache_read_tokens": rollup.cache_read_tokens,
        "cache_write_tokens": rollup.cache_write_tokens,
        "reasoning_tokens": rollup.reasoning_tokens,
    }
    usage = summarize_runtime_job({"runtime": "codex", "usage": [row]}, terminal=True)
    return {
        "status": usage.status,
        **(usage.totals.model_dump() if usage.totals else {}),
    }


def _context(events: list) -> dict:
    """The turn's context profile, from the events as they are stored."""
    accumulator = ContextProfileAccumulator(attempt_id=1, job_id="job")
    accumulator.extend(
        {"seq": seq, "event_type": event.event_type, "payload": event.payload}
        for seq, event in enumerate(events, 1)
    )
    return accumulator.finish()


def _started(thread: str, turn: str) -> dict:
    return {"method": "turn/started", "params": {"threadId": thread, "turn": {"id": turn}}}


def _counted(events: list) -> list[str]:
    return [event.payload["usage_id"] for event in events if event.event_type == "usage"]


def _uncounted(events: list) -> list[dict]:
    return [
        event.payload["notification"]["params"]
        for event in events
        if event.event_type == "raw"
        and event.payload["notification"].get("method") == "thread/tokenUsage/updated"
    ]


def test_the_pinned_turn_carries_no_usage_of_its_own():
    """Why ``turn/completed`` is not read for usage: the pinned Turn has no such field."""
    turn = json.loads((_SCHEMAS / "TurnCompletedNotification.json").read_text())
    assert "usage" not in turn["definitions"]["Turn"]["properties"]


def test_two_turns_on_one_resident_thread_count_each_call_once_with_its_subagent(tmp_path):
    process, session = _session(tmp_path)
    first_call = _usage("thread-a", "turn-a", last=(1000, 800, 50, 20), total=(1000, 800, 50, 20))
    child_call = _usage("child-t", "child-turn", last=(300, 0, 40, 10), total=(300, 0, 40, 10))
    first = _run(
        process,
        session,
        "turn-a",
        _started("thread-a", "turn-a"),
        first_call,
        # Repeated without a new model call: the same total, counted once.
        first_call,
        _spawn("thread-a", "child-t"),
        child_call,
        child_call,
        _usage("thread-a", "turn-a", last=(1200, 1000, 60, 0), total=(2200, 1800, 110, 20)),
        # A notification naming another turn of this thread is not this turn's.
        _usage("thread-a", "turn-old", last=(9, 9, 9, 9), total=(9000, 9, 9, 9)),
        _completed("child-t", "child-turn"),
        _completed("thread-a", "turn-a"),
    )
    assert _counted(first) == [
        "codex:thread-a:1050",
        "codex:thread-a:1050",
        "codex:child-t:340",
        "codex:child-t:340",
        "codex:thread-a:2310",
    ]
    child = next(event for event in first if event.payload.get("usage_id") == "codex:child-t:340")
    assert child.payload["agent_thread_id"] == "child-t"
    assert child.payload["parent_tool_use_id"] == "call-child-t"
    assert [params["turnId"] for params in _uncounted(first)] == ["turn-old"]
    assert _summary(first) == {
        "status": "available",
        "tokens_in": 1000 + 300 + 1200,
        "tokens_out": 50 + 40 + 60,
        "cache_read": 800 + 0 + 1000,
        "cache_write": 0,
        # Part of output, never added to it.
        "reasoning": 20 + 10 + 0,
    }

    context = _context(first)
    # Each call's own size: Codex's input already includes the 800 and 1000 cached tokens.
    assert [point[3] for point in context["requests"]] == [1000, 1200]
    assert context["summary"]["context_window"] == 200_000
    assert (context["subagent_requests"], context["subagent_peak"]) == (1, 300)

    # The thread's total carries the first turn; the second counts only its own call.
    second = _run(
        process,
        session,
        "turn-b",
        # The first turn's subagent is still talking: not this turn's to claim.
        _usage("child-t", "child-turn-2", last=(100, 0, 5, 0), total=(400, 0, 45, 10)),
        _usage("thread-a", "turn-b", last=(1500, 1400, 70, 30), total=(3700, 3200, 180, 50)),
        _usage("thread-a", "turn-b", last=(1500, 1400, 70, 30), total=(3700, 3200, 180, 50)),
        _completed("thread-a", "turn-b"),
    )
    assert _counted(second) == ["codex:thread-a:3880", "codex:thread-a:3880"]
    assert [params["threadId"] for params in _uncounted(second)] == ["child-t"]
    assert _summary(second, attempt_id=2) == {
        "status": "available",
        "tokens_in": 1500,
        "tokens_out": 70,
        "cache_read": 1400,
        "cache_write": 0,
        "reasoning": 30,
    }


def _estimate(thread: str, turn: str, *, last: dict, total: dict) -> dict:
    """Codex's own estimate of the context: a total with every count beside it 0."""
    notification = _usage(thread, turn, last=(0, 0, 0, 0), total=(0, 0, 0, 0))
    usage = notification["params"]["tokenUsage"]
    usage["last"].update(last)
    usage["total"].update(total)
    _USAGE_SCHEMA.validate(notification["params"])
    return notification


@pytest.mark.parametrize(
    ("last", "total"),
    [
        # Codex 0.174.0's ``recompute_token_usage`` after compacting: the total is the thread's.
        ({"totalTokens": 9_000}, _counts(1000, 0, 50, 20)),
        # Its ``fill_to_context_window`` when a request exceeds the window, with room left ...
        ({"totalTokens": 198_950}, {"totalTokens": 200_000}),
        # ... and once the thread's total has passed the window.
        ({"totalTokens": 0}, {"totalTokens": 200_000}),
    ],
)
def test_codexs_own_estimate_is_no_model_call(tmp_path, last, total):
    process, session = _session(tmp_path)
    call = _usage("thread-a", "turn-a", last=(1000, 0, 50, 20), total=(1000, 0, 50, 20))
    estimate = _estimate("thread-a", "turn-a", last=last, total=total)
    events = _run(process, session, "turn-a", call, estimate, _completed("thread-a", "turn-a"))
    assert _counted(events) == ["codex:thread-a:1050"]
    # Kept as it came, with the total that tells it from a call without counts.
    assert _uncounted(events) == [estimate["params"]]
    assert _summary(events)["tokens_in"] == 1000

    summary = _context(events)["summary"]
    assert (summary["main_requests"], summary["latest_prompt_tokens"]) == (1, 1000)


def test_a_call_whose_endpoint_reports_no_counts_is_still_a_call(tmp_path):
    process, session = _session(tmp_path)
    call = _usage("thread-a", "turn-a", last=(0, 0, 0, 0), total=(0, 0, 0, 0))
    events = _run(process, session, "turn-a", call, _completed("thread-a", "turn-a"))
    assert _counted(events) == ["codex:thread-a:0"]


def test_a_resumed_thread_counts_only_the_calls_of_the_turn_it_runs(tmp_path):
    """The restored thread total needs no baseline: each call is its own ``last``."""
    process, session = _session(tmp_path, resume="thread-prev")
    events = _run(
        process,
        session,
        "turn-r",
        # A report that names a turn of the earlier process: not this one's.
        _usage("thread-prev", "turn-before", last=(800, 0, 30, 0), total=(90000, 0, 4000, 0)),
        _started("thread-prev", "turn-r"),
        _usage("thread-prev", "turn-r", last=(500, 400, 20, 5), total=(90500, 400, 4020, 5)),
        _completed("thread-prev", "turn-r"),
    )
    assert _counted(events) == ["codex:thread-prev:94520"]
    assert _summary(events)["tokens_in"] == 500
    assert _summary(events)["tokens_out"] == 20
    assert _summary(events)["reasoning"] == 5
    assert [point[3] for point in _context(events)["requests"]] == [500]


def _compaction(thread: str, turn: str, *reports: dict) -> list[dict]:
    """A compaction, with the usage reports Codex sends while it lasts."""
    item = {"type": "contextCompaction", "id": f"compaction-{turn}"}
    params = {"threadId": thread, "turnId": turn, "item": item}
    return [
        {"method": "item/started", "params": params},
        *reports,
        {"method": "item/completed", "params": params},
    ]


def test_a_turn_that_starts_with_a_compaction_does_not_count_the_last_call_again(tmp_path):
    """Codex 0.174.0: the provider's answer to the compaction repeats the latest report."""
    process, session = _session(tmp_path)
    big = {"last": (190_000, 0, 100, 0), "total": (190_000, 0, 100, 0)}
    first = _run(
        process,
        session,
        "turn-a",
        _usage("thread-a", "turn-a", **big),
        _completed("thread-a", "turn-a"),
    )
    assert _summary(first)["tokens_in"] == 190_000

    second = _run(
        process,
        session,
        "turn-b",
        *_compaction(
            "thread-a",
            "turn-b",
            _usage("thread-a", "turn-b", **big),
            # Again when the compaction's request is retried.
            _usage("thread-a", "turn-b", **big),
            _usage("thread-a", "turn-b", last=(900, 0, 50, 0), total=(190_900, 0, 150, 0)),
            _estimate(
                "thread-a", "turn-b", last={"totalTokens": 7_000}, total=_counts(190_900, 0, 150, 0)
            ),
        ),
        _usage("thread-a", "turn-b", last=(1500, 0, 20, 0), total=(192_400, 0, 170, 0)),
        _completed("thread-a", "turn-b"),
    )
    assert _counted(second) == ["codex:thread-a:191050", "codex:thread-a:192570"]
    assert _summary(second, attempt_id=2)["tokens_in"] == 900 + 1500
    assert [point[3] for point in _context(second)["requests"]] == [900, 1500]


@pytest.mark.parametrize("compacted_by", ["codex", "provider"])
def test_a_resumed_turn_that_starts_with_a_compaction_counts_only_its_own_calls(
    tmp_path, compacted_by
):
    """The earlier process counted the call that the first report repeats."""
    history = _history(tmp_path, _stored(190_000, 0, 100, 0))
    process, session = _session(tmp_path, resume="thread-prev", history=history)
    before = _counts(190_000, 0, 100, 0)
    if compacted_by == "codex":
        reports = [
            _usage("thread-prev", "turn-r", last=(190_000, 0, 100, 0), total=(190_000, 0, 100, 0)),
            _usage("thread-prev", "turn-r", last=(900, 0, 50, 0), total=(190_900, 0, 150, 0)),
        ]
        total, counted = (192_400, 0, 170, 0), [900, 1500]
    else:
        # A ChatGPT sign-in's provider compacts, and Codex reports no call for it.
        reports = [_estimate("thread-prev", "turn-r", last={"totalTokens": 7_000}, total=before)]
        total, counted = (191_500, 0, 120, 0), [1500]
    events = _run(
        process,
        session,
        "turn-r",
        *_compaction("thread-prev", "turn-r", *reports),
        _usage("thread-prev", "turn-r", last=(1500, 0, 20, 0), total=total),
        _completed("thread-prev", "turn-r"),
    )
    assert _summary(events)["tokens_in"] == sum(counted)
    assert [point[3] for point in _context(events)["requests"]] == counted


def test_a_resumed_turn_whose_first_answer_breaks_off_does_not_count_the_last_call_again(tmp_path):
    """Codex 0.174.0: each cut or failed answer repeats the latest report, no compaction needed."""
    # 0.138.0 writes and reports no count of the input written to the cache.
    before = _stored(5000, 40, 100, 7)
    del before["cache_write_input_tokens"]
    history = _history(tmp_path, _stored(900, 0, 10, 0), before, None)
    process, session = _session(tmp_path, resume="thread-prev", history=history)
    [read] = [
        sent for line in process.sent if "command/exec" in (sent := json.loads(line)).values()
    ]
    assert read["params"]["command"][-2:] == [LAST_TOTAL_SCRIPT, str(history)]
    # A command is otherwise started in Codex's own sandbox, which fails inside a container.
    assert read["params"]["sandboxPolicy"] == {"type": "dangerFullAccess"}
    repeat = _usage("thread-prev", "turn-r", last=(5000, 40, 100, 7), total=(5000, 40, 100, 7))
    stopped = _run(process, session, "turn-r", repeat, repeat, _completed("thread-prev", "turn-r"))
    assert _counted(stopped) == []
    assert _summary(stopped)["status"] == "unavailable"

    events = _run(
        process,
        session,
        "turn-s",
        _usage("thread-prev", "turn-s", last=(5000, 40, 100, 7), total=(5000, 40, 100, 7)),
        _usage("thread-prev", "turn-s", last=(1500, 0, 20, 0), total=(6500, 40, 120, 7)),
        _completed("thread-prev", "turn-s"),
    )
    assert _summary(events)["tokens_in"] == 1500


def test_a_resumed_thread_counts_a_call_that_returns_to_the_total_it_had(tmp_path):
    """The total was set to the window's size in between, so the call is a new one."""
    before = {**_stored(900, 0, 50, 0), "total_tokens": 200_950}
    history = _history(tmp_path, before)
    process, session = _session(tmp_path, resume="thread-prev", history=history)
    full = _estimate(
        "thread-prev", "turn-r", last={"totalTokens": 9_000}, total={"totalTokens": 200_000}
    )
    call = _usage("thread-prev", "turn-r", last=(900, 0, 50, 0), total=(900, 0, 50, 0))
    call["params"]["tokenUsage"]["total"]["totalTokens"] = 200_950
    events = _run(process, session, "turn-r", full, call, _completed("thread-prev", "turn-r"))
    assert _summary(events)["tokens_in"] == 900


@pytest.mark.parametrize(
    "answer",
    [
        {"error": {"code": -32603, "message": "exec failed: timed out"}},
        {"result": {"exitCode": 1, "stdout": "", "stderr": "cannot mmap an empty file"}},
        {"result": {"exitCode": 0, "stdout": "[]\n", "stderr": ""}},
    ],
)
def test_a_resume_that_cannot_read_the_last_total_still_starts_and_counts(tmp_path, answer):
    """The total only tells a repeat from a call; without it every report counts."""
    history = _history(tmp_path, None)
    process, session = _session(tmp_path, resume="thread-prev", history=history, answer=answer)
    call = _usage("thread-prev", "turn-r", last=(500, 0, 20, 0), total=(90_500, 0, 4020, 0))
    events = _run(process, session, "turn-r", call, _completed("thread-prev", "turn-r"))
    assert _summary(events)["tokens_in"] == 500


def test_a_call_that_brings_the_thread_back_to_an_earlier_total_is_counted(tmp_path):
    """A request past the window sets the total to the window's size, each time it happens."""
    process, session = _session(tmp_path)
    for turn in ("turn-a", "turn-b"):
        full = _estimate(
            "thread-a", turn, last={"totalTokens": 9_000}, total={"totalTokens": 200_000}
        )
        call = _usage("thread-a", turn, last=(900, 0, 50, 0), total=(900, 0, 50, 0))
        call["params"]["tokenUsage"]["total"]["totalTokens"] = 200_950
        events = _run(process, session, turn, full, call, _completed("thread-a", turn))
        assert _summary(events)["tokens_in"] == 900


@pytest.mark.parametrize("model_calls", [1, 2])
def test_calls_without_counts_are_counted_in_every_turn(tmp_path, model_calls):
    """They leave the thread's total as it was, which is no sign of a repeat."""
    process, session = _session(tmp_path)
    known = _usage("thread-a", "turn-a", last=(1000, 0, 50, 0), total=(1000, 0, 50, 0))
    _run(process, session, "turn-a", known, _completed("thread-a", "turn-a"))
    for turn in ("turn-b", "turn-c"):
        call = _usage("thread-a", turn, last=(0, 0, 0, 0), total=(1000, 0, 50, 0))
        events = _run(process, session, turn, *[call] * model_calls, _completed("thread-a", turn))
        assert _counted(events) == ["codex:thread-a:1050"] * model_calls


def test_a_call_whose_endpoint_reports_no_sum_is_counted_in_every_turn(tmp_path):
    """The counts of the total still rise, so it is no repeat."""
    process, session = _session(tmp_path)
    for number, turn in enumerate(("turn-a", "turn-b"), 1):
        call = _usage("thread-a", turn, last=(100, 0, 5, 0), total=(100 * number, 0, 5 * number, 0))
        for counts in ("last", "total"):
            call["params"]["tokenUsage"][counts]["totalTokens"] = 0
        events = _run(process, session, turn, call, _completed("thread-a", turn))
        assert _summary(events)["tokens_in"] == 100


def test_a_subagent_spawned_before_this_process_is_not_credited_to_a_turn(tmp_path):
    """No spawn was seen, so no turn can be proven to own its calls: kept raw, counted nowhere."""
    process, session = _session(tmp_path, resume="thread-prev")
    events = _run(
        process,
        session,
        "turn-r",
        _usage("orphan-t", "orphan-turn", last=(70, 0, 7, 0), total=(70, 0, 7, 0)),
        _completed("thread-prev", "turn-r"),
    )
    assert _counted(events) == []
    assert [params["threadId"] for params in _uncounted(events)] == ["orphan-t"]
    # A turn whose agent reported nothing it can claim is unavailable, never zero.
    assert _summary(events) == {"status": "unavailable"}


@pytest.mark.parametrize(
    "broken",
    [
        {"last": None},
        {"total": {"totalTokens": -1}},
        {"last": {"outputTokens": True}},
    ],
)
def test_a_malformed_report_is_kept_raw_rather_than_partly_counted(tmp_path, broken):
    process, session = _session(tmp_path)
    notification = _usage("thread-a", "turn-a", last=(10, 0, 1, 0), total=(10, 0, 1, 0))
    usage = notification["params"]["tokenUsage"]
    for key, value in broken.items():
        usage[key] = value if value is None else {**usage[key], **value}
    events = _run(process, session, "turn-a", notification, _completed("thread-a", "turn-a"))
    assert _counted(events) == []
    assert _summary(events) == {"status": "unavailable"}


@pytest.mark.parametrize("window", [None, 0, -1, True, "200000"])
def test_a_call_without_a_readable_window_still_counts_and_names_none(tmp_path, window):
    process, session = _session(tmp_path)
    call = _usage("thread-a", "turn-a", last=(10, 4, 1, 0), total=(10, 4, 1, 0))
    call["params"]["tokenUsage"]["modelContextWindow"] = window
    events = _run(process, session, "turn-a", call, _completed("thread-a", "turn-a"))
    [usage] = [event.payload for event in events if event.event_type == "usage"]
    assert "context_window" not in usage
    assert _summary(events)["tokens_in"] == 10
    assert _context(events)["summary"]["latest_prompt_tokens"] == 10
