"""Context profiles: per-runtime request sizes, compactions, and their honesty."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.support.context_cuts import profile_at_every_cut

from cloud_agent.context.context_profile import (
    CONTEXT_PROFILE_VERSION,
    MAX_ATTEMPT_POINTS,
    POINT_FIELDS,
)
from cloud_agent.context.context_view import assemble_thread_context

T0 = datetime(2026, 10, 1, tzinfo=UTC)


def _events(*rows: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": 100 + seq,
            "seq": seq,
            "event_type": kind,
            "created_at": T0 + timedelta(seconds=seq),
            "payload": payload,
        }
        for seq, (kind, payload) in enumerate(rows, start=1)
    ]


def _profile(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return profile_at_every_cut(rows)


def _claude_usage(usage_id: str, input_tokens: int, read: int, write: int, out: int, **extra: Any):
    return {
        "usage": {
            "input_tokens": input_tokens,
            "cache_read_input_tokens": read,
            "cache_creation_input_tokens": write,
            "output_tokens": out,
        },
        "usage_id": usage_id,
        **extra,
    }


def test_claude_blocks_of_one_response_are_one_request():
    profile = _profile(
        _events(
            ("lifecycle", {"phase": "init", "model": "claude-sonnet"}),
            ("thinking", {**_claude_usage("msg_1", 10, 1000, 200, 1), "chars": 40}),
            ("tool_use", {**_claude_usage("msg_1", 10, 1000, 200, 30), "chars": 80}),
            ("tool_result", {"chars": 4000, "truncated": True}),
            ("message", {**_claude_usage("msg_2", 5, 1300, 50, 12), "chars": 400}),
            (
                "lifecycle",
                {
                    "phase": "result",
                    "usage": {"input_tokens": 999},
                    "usage_scope": "attempt",
                    "context_windows": {"claude-sonnet": 200_000, "claude-haiku": 100_000},
                },
            ),
        )
    )
    summary = profile["summary"]
    assert profile["v"] == CONTEXT_PROFILE_VERSION
    assert summary["main_requests"] == 2
    # 10 + 1000 + 200, then 5 + 1300 + 50; the attempt-scope total is no request.
    assert [point[3] for point in profile["requests"]] == [1210, 1355]
    assert profile["requests"][0][7] == 30  # output grew across the blocks
    # The init model picks its own window out of the two reported.
    assert summary["context_window"] == 200_000
    categories = profile["content"]["categories"]
    assert {key: value["chars"] for key, value in categories.items()} == {
        "assistant": 400,
        "reasoning": 40,
        "tool_calls": 80,
        "tool_results": 4000,
    }
    assert profile["content"]["basis"] == "chars_cjk_v1"
    assert profile["content"]["truncated"] is True


def _sizes(profile: dict[str, Any]) -> list[int | None]:
    prompt = POINT_FIELDS.index("prompt_tokens")
    return [point[prompt] for point in profile["requests"]]


def test_a_claude_request_that_began_without_its_size_takes_the_one_its_end_reports():
    """Our chat-completions translator knows a call's input only as its answer ends."""
    first = [
        ("thinking", {**_claude_usage("msg_1", 0, 0, 0, 0), "chars": 40}),
        ("tool_use", {**_claude_usage("msg_1", 0, 0, 0, 0), "chars": 80}),
        ("usage", _claude_usage("msg_1", 100, 48_000, 0, 30)),
        ("tool_result", {"chars": 4000}),
    ]
    # Answered wholly from the cache: it has a size all the same.
    second = [
        ("message", {**_claude_usage("msg_2", 0, 0, 0, 0), "chars": 400}),
        ("usage", _claude_usage("msg_2", 0, 48_900, 0, 9)),
    ]
    profile = _profile(_events(*first, *second))
    assert _sizes(profile) == [48_100, 48_900]
    assert profile["requests"][0][4:7] == [48_000, 0, 100]
    assert profile["summary"]["peak_prompt_tokens"] == 48_900
    assert profile["summary"]["latest_prompt_tokens"] == 48_900
    assert profile["totals"]["main"]["prompt_tokens"] == 97_000


def test_a_claude_requests_reported_size_is_not_replaced():
    profile = _profile(
        _events(
            ("message", _claude_usage("msg_1", 10, 1000, 200, 1)),
            ("usage", _claude_usage("msg_1", 9, 9, 9, 30)),
        )
    )
    assert _sizes(profile) == [1210]


def test_a_request_whose_size_no_one_reported_is_unknown_and_never_zero():
    codex_step = _codex("thread/tokenUsage/updated", _codex_usage(0, 0, 0, 7, None))
    opencode_step = _step("prt_1", 0, 0, 0, 7, 0)
    pi_step = {"input_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0}
    claude = [
        ("message", _claude_usage("msg_1", 0, 0, 0, 0)),
        ("usage", {"usage": {"output_tokens": 7}, "usage_id": "msg_1"}),
    ]
    for rows in (claude, [("raw", codex_step)], [("raw", opencode_step)], [("usage", pi_step)]):
        profile = _profile(_events(*rows))
        assert profile["requests"][0][3:7] == [None, None, None, None]
        assert profile["summary"]["main_requests"] == 1
        assert profile["summary"]["peak_prompt_tokens"] is None
        assert profile["summary"]["latest_prompt_tokens"] is None
        assert profile["summary"]["latest_observed_at"] is not None
        assert profile["totals"]["main"]["prompt_tokens"] == 0


def test_the_latest_size_is_unknown_when_only_earlier_requests_reported_theirs():
    profile = _profile(
        _events(
            ("message", _claude_usage("msg_1", 10, 1000, 200, 1)),
            ("message", _claude_usage("msg_2", 0, 0, 0, 0)),
            ("lifecycle", {"phase": "result"}),
        )
    )
    assert _sizes(profile) == [1210, None]
    assert profile["summary"]["peak_prompt_tokens"] == 1210
    assert profile["summary"]["latest_prompt_tokens"] is None


def test_the_stages_of_a_startup_are_no_part_of_a_profile():
    turn = _events(
        ("stage", {"began": "startup"}),
        ("stage", {"ended": "startup", "facts": {"startup_path": "new_group"}}),
        ("lifecycle", {"phase": "init", "model": "claude-sonnet"}),
        ("message", _claude_usage("msg_1", 10, 1000, 200, 1)),
        ("stage", {"began": "startup"}),
    )
    assert _profile(turn) == _profile([event for event in turn if event["event_type"] != "stage"])


def test_an_unsized_request_is_listed_once_its_answer_has_ended():
    """Its size may come with the end, so until then the one before it is the latest."""
    rows = [
        ("message", _claude_usage("msg_1", 10, 1000, 200, 1)),
        ("tool_result", {"chars": 4000}),
        ("thinking", _claude_usage("msg_2", 0, 0, 0, 0)),
        ("raw", {"preview_id": "msg_2:1", "delta": "I am"}),
        ("model_request", {"outcome": "completed", "model": "claude-haiku"}),
        ("thinking", {**_claude_usage("msg_9", 5, 5, 5, 1), "parent_tool_use_id": "toolu_1"}),
        ("message", _claude_usage("msg_2", 0, 0, 0, 0)),
    ]
    assert _sizes(_profile(_events(*rows))) == [1210]
    ends = [
        ("usage", {"usage": {"output_tokens": 7}, "usage_id": "msg_2"}),
        ("tool_result", {"chars": 1}),
        ("message", _claude_usage("msg_3", 0, 0, 0, 0)),
        ("lifecycle", {"phase": "result"}),
    ]
    for end in ends:
        assert _sizes(_profile(_events(*rows, end))) == [1210, None]


def test_a_subagent_without_a_reported_size_is_counted_with_no_peak():
    unsized = {**_claude_usage("msg_1", 0, 0, 0, 0), "parent_tool_use_id": "toolu_1"}
    sized = {**_claude_usage("msg_2", 10, 0, 0, 0), "parent_tool_use_id": "toolu_1"}
    profile = _profile(_events(("message", unsized)))
    assert (profile["subagent_requests"], profile["subagent_peak"]) == (1, None)
    profile = _profile(_events(("message", unsized), ("message", sized)))
    assert (profile["subagent_requests"], profile["subagent_peak"]) == (2, 10)


def test_claude_subagent_requests_are_counted_apart_from_the_main_context():
    profile = _profile(
        _events(
            ("message", _claude_usage("a", 10, 0, 0, 1)),
            ("message", _claude_usage("b", 50_000, 0, 0, 1, parent_tool_use_id="toolu_1")),
            ("message", {**_claude_usage("c", 20, 0, 0, 1), "chars": 8}),
        )
    )
    assert profile["summary"]["main_requests"] == 2
    assert profile["summary"]["peak_prompt_tokens"] == 20
    assert profile["subagent_requests"] == 1
    assert profile["subagent_peak"] == 50_000


def test_claude_without_a_reported_window_or_compaction_has_neither():
    profile = _profile(
        _events(
            ("message", _claude_usage("a", 10, 90_000, 0, 1)),
            ("message", _claude_usage("b", 10, 1_000, 0, 1)),
        )
    )
    assert profile["summary"]["context_window"] is None
    assert [point[8] for point in profile["requests"]] == [None, None]
    # A drop without a reported compaction is not a compaction.
    assert profile["summary"]["compactions"] == 0
    assert profile["compactions"] == []


def test_claude_compaction_with_and_without_the_clis_sizes():
    profile = _profile(
        _events(
            ("message", {**_claude_usage("a", 10, 90_000, 0, 1), "chars": 4000}),
            ("lifecycle", {"phase": "compact_boundary"}),
            (
                "lifecycle",
                {
                    "phase": "compact_boundary",
                    "compaction": {"trigger": "auto", "pre_tokens": 95_000},
                },
            ),
            ("message", {**_claude_usage("b", 10, 9_000, 0, 1), "chars": 12}),
        )
    )
    first, second = profile["compactions"]
    assert first["trigger"] is None and first["pre_tokens"] is None
    assert second["trigger"] == "auto" and second["pre_tokens"] == 95_000
    assert second["post_tokens"] is None
    assert profile["summary"]["compactions"] == 2
    assert profile["summary"]["compacted_after_latest"] is False
    # Each stored item is counted once, whether or not a compaction followed it.
    assistant = profile["content"]["categories"]["assistant"]
    assert (assistant["chars"], assistant["items"]) == (4012, 2)


def _codex(method: str, params: dict[str, Any], **owner: str) -> dict[str, Any]:
    return {"notification": {"method": method, "params": params}, **owner}


def _codex_usage(
    total: int, last_input: int, cached: int, out: int, window: int | None, write: int = 0
):
    return {
        "turnId": "t1",
        "tokenUsage": {
            "total": {"totalTokens": total},
            "last": {
                "inputTokens": last_input,
                "cachedInputTokens": cached,
                "cacheWriteInputTokens": write,
                "outputTokens": out,
            },
            "modelContextWindow": window,
        },
    }


def test_codex_token_usage_is_the_last_request_with_its_window():
    repeat = _codex("thread/tokenUsage/updated", _codex_usage(1500, 1200, 1000, 300, 272_000))
    profile = _profile(
        _events(
            ("raw", repeat),
            # Same totals again (Codex resends them): not another request.
            ("raw", repeat),
            (
                "raw",
                _codex("thread/tokenUsage/updated", _codex_usage(3200, 1500, 1200, 200, 272_000)),
            ),
            (
                "raw",
                _codex(
                    "thread/tokenUsage/updated",
                    _codex_usage(9000, 40_000, 0, 1, None),
                    agent_thread_id="sub-1",
                ),
            ),
        )
    )
    assert profile["summary"]["main_requests"] == 2
    assert [point[3] for point in profile["requests"]] == [1200, 1500]
    # OpenAI input includes cached input: uncached is the difference.
    assert profile["requests"][0][6] == 200
    assert profile["summary"]["context_window"] == 272_000
    assert profile["subagent_requests"] == 1


def test_codexs_estimate_after_compacting_leaves_the_last_requests_size():
    request = _codex_usage(1500, 1200, 1000, 300, 272_000)
    estimate = _codex_usage(1500, 0, 0, 0, 272_000)
    estimate["tokenUsage"]["last"]["totalTokens"] = 9_000
    rows = [("raw", _codex("thread/tokenUsage/updated", usage)) for usage in (request, estimate)]
    # A subagent's compaction is no request of the subagent either.
    rows.append(("raw", _codex("thread/tokenUsage/updated", estimate, agent_thread_id="sub-1")))
    profile = _profile(_events(*rows))
    assert _sizes(profile) == [1200]
    assert profile["summary"]["latest_prompt_tokens"] == 1200
    assert profile["subagent_requests"] == 0


def test_codex_input_already_holds_its_cache_writes():
    usage = _codex_usage(1500, 10_000, 8_000, 300, None, write=500)
    profile = _profile(_events(("raw", _codex("thread/tokenUsage/updated", usage))))

    assert profile["requests"][0][3:7] == [10_000, 8_000, 500, 1_500]


def _codex_call(
    total: int, last_input: int, cached: int, out: int, *, thread: str = "main", **extra: Any
) -> dict[str, Any]:
    """The ``usage`` event the host stores for a Codex call it counted."""
    return {
        "input_tokens": last_input,
        "output_tokens": out,
        "cache_read_tokens": cached,
        "cache_write_tokens": 0,
        "reasoning_output_tokens": 0,
        "usage_id": f"codex:{thread}:{total}",
        **extra,
    }


def test_a_counted_codex_call_holds_its_cache_and_names_its_window():
    profile = _profile(
        _events(
            ("usage", _codex_call(1500, 1200, 1000, 300, context_window=272_000)),
            ("usage", _codex_call(3200, 1500, 1200, 200, context_window=272_000)),
        )
    )
    # Prompt, cache read, cache write, uncached: the cache is part of the input.
    assert [point[3:7] for point in profile["requests"]] == [
        [1200, 1000, 0, 200],
        [1500, 1200, 0, 300],
    ]
    assert [point[8] for point in profile["requests"]] == [272_000, 272_000]
    assert profile["summary"]["peak_prompt_tokens"] == 1500
    assert profile["summary"]["context_window"] == 272_000
    assert profile["totals"]["main"]["prompt_tokens"] == 2700
    # Codex reports a call after its answer, unlike pi.
    assert profile["sources"] == ["codex_token_usage"]


def test_a_codex_call_recorded_without_its_window_keeps_its_size():
    profile = _profile(_events(("usage", _codex_call(1500, 1200, 1000, 300))))
    assert profile["requests"][0][3] == 1200
    assert profile["summary"]["context_window"] is None


def test_a_codex_call_reported_again_is_one_request():
    call = _codex_call(1500, 1200, 1000, 300, context_window=272_000)
    child = _codex_call(340, 300, 0, 40, thread="sub-1", agent_thread_id="sub-1")
    profile = _profile(
        _events(
            ("usage", call),
            ("usage", child),
            # Again, with another agent's call between, and as the host once stored Codex's
            # estimate after compacting: before it kept the window.
            ("usage", call),
            ("usage", child),
            ("usage", _codex_call(1500, 0, 0, 0)),
        )
    )
    assert [point[3] for point in profile["requests"]] == [1200]
    assert profile["subagent_requests"] == 1


def test_a_codex_call_without_counts_is_a_request_of_unknown_size():
    # It leaves the thread's total as it was, unlike a call with counts.
    window = 272_000
    counted = [
        ("usage", _codex_call(1500, 1200, 1000, 300, context_window=window)),
        ("usage", _codex_call(1500, 0, 0, 0, context_window=window)),
    ]
    reported = [
        ("raw", _codex("thread/tokenUsage/updated", _codex_usage(1500, 1200, 1000, 300, window))),
        ("raw", _codex("thread/tokenUsage/updated", _codex_usage(1500, 0, 0, 0, window))),
    ]
    for call, uncounted in (counted, reported):
        profile = _profile(_events(call, uncounted, uncounted))
        assert _sizes(profile) == [1200, None]
        assert profile["summary"]["latest_prompt_tokens"] is None


def test_a_codex_subagents_calls_are_not_the_conversations():
    owner = {"thread": "sub-1", "agent_thread_id": "sub-1", "parent_tool_use_id": "call-1"}
    unowned = _codex("thread/tokenUsage/updated", _codex_usage(340, 300, 0, 40, None))
    profile = _profile(
        _events(
            ("usage", _codex_call(1500, 1200, 1000, 300)),
            # Read before its spawn was, so the host counted it only as it came again.
            ("raw", {**unowned, "agent_thread_id": "sub-1"}),
            ("usage", _codex_call(340, 300, 0, 40, **owner)),
            ("usage", _codex_call(90_000, 80_000, 70_000, 9, **owner)),
        )
    )
    assert [point[3] for point in profile["requests"]] == [1200]
    assert (profile["subagent_requests"], profile["subagent_peak"]) == (2, 80_000)


def test_a_codex_call_replayed_on_resume_is_the_earlier_runs():
    replayed = _codex_usage(1500, 1200, 1000, 300, 272_000)  # names turn t1
    started = _codex("turn/started", {"turn": {"id": "t2"}})
    refreshed = _codex_call(1500, 1200, 1000, 300)
    own = _codex_call(3200, 1500, 1200, 200)
    replay = ("raw", _codex("thread/tokenUsage/updated", replayed))
    profile = _profile(
        _events(
            replay,
            ("raw", started),
            # The earlier call's total under the new turn is still that call.
            ("usage", refreshed),
            replay,
            ("usage", own),
        )
    )
    assert [point[3] for point in profile["requests"]] == [1500]
    # A run that ends before its first call made no request.
    assert _profile(_events(replay, ("raw", started)))["summary"]["main_requests"] == 0


def test_codex_calls_recorded_before_the_host_counted_them_are_requests():
    child_turn = _codex("turn/started", {"turn": {"id": "c1"}}, agent_thread_id="sub-1")
    rows = _events(
        ("raw", _codex("turn/started", {"turn": {"id": "t1"}})),
        ("raw", child_turn),
        ("raw", _codex("thread/tokenUsage/updated", _codex_usage(1500, 1200, 1000, 300, 272_000))),
        ("raw", _codex("thread/tokenUsage/updated", _codex_usage(3200, 1500, 1200, 200, 272_000))),
    )
    assert [point[3] for point in _profile(rows)["requests"]] == [1200, 1500]


def test_codex_compaction_item_and_deprecated_notification_count_once():
    profile = _profile(
        _events(
            ("raw", _codex("thread/compacted", {"turnId": "t1"})),
            (
                "raw",
                _codex(
                    "item/completed",
                    {"turnId": "t1", "item": {"id": "c1", "type": "contextCompaction"}},
                ),
            ),
            (
                "raw",
                _codex(
                    "item/completed",
                    {"turnId": "t1", "item": {"id": "c1", "type": "contextCompaction"}},
                ),
            ),
        )
    )
    assert [c["source"] for c in profile["compactions"]] == ["codex_context_compaction"]


def test_pi_usage_adds_the_cache_back_into_the_prompt():
    profile = _profile(
        _events(
            (
                "usage",
                {
                    "input_tokens": 100,
                    "cache_read_tokens": 4000,
                    "cache_write_tokens": 50,
                    "output_tokens": 20,
                    "model": "glm-4.6",
                },
            ),
            (
                "lifecycle",
                {
                    "phase": "compact_boundary",
                    "completed": True,
                    "compaction": {"trigger": "threshold", "pre_tokens": 4150},
                },
            ),
            ("lifecycle", {"phase": "compaction_aborted", "completed": False, "compaction": {}}),
        )
    )
    assert profile["requests"][0][3] == 4150
    assert profile["requests"][0][9] == "glm-4.6"
    assert profile["summary"]["compactions"] == 1  # the aborted one did not happen
    assert profile["summary"]["compacted_after_latest"] is True


def _bridge(event: dict[str, Any]) -> dict[str, Any]:
    return {"raw_text": json.dumps({"bridge": "event", "turn_id": "x", "event": event})}


def _step(part_id: str, uncached: int, read: int, write: int, out: int, reasoning: int):
    return _bridge(
        {
            "type": "message.part.updated",
            "properties": {
                "part": {
                    "id": part_id,
                    "type": "step-finish",
                    "tokens": {
                        "input": uncached,
                        "output": out,
                        "reasoning": reasoning,
                        "cache": {"read": read, "write": write},
                    },
                }
            },
        }
    )


def test_opencode_steps_and_compaction_from_stored_bridge_lines():
    profile = _profile(
        _events(
            ("raw", _step("p1", 300, 9000, 100, 40, 10)),
            ("raw", _step("p1", 300, 9000, 100, 40, 10)),
            (
                "raw",
                _bridge(
                    {
                        "type": "message.part.updated",
                        "properties": {"part": {"type": "compaction", "auto": True}},
                    }
                ),
            ),
            ("raw", _bridge({"type": "session.compacted", "properties": {"sessionID": "s"}})),
            ("raw", {"raw_text": '{"bridge":"event","event":{"type":"message.part.updated","prop'}),
        )
    )
    assert profile["summary"]["main_requests"] == 1
    assert profile["requests"][0][3] == 9400
    assert profile["requests"][0][7] == 50
    assert profile["compactions"][0]["trigger"] == "auto"
    assert profile["unparsed_raw"] == 1


def test_a_claude_requests_output_is_what_its_end_reported():
    started = _claude_usage("m1", 10, 90, 0, 1)
    ended = {"usage": {"output_tokens": 420}, "usage_id": "m1"}
    profile = _profile(_events(("message", started), ("usage", ended), ("message", started)))

    assert [(row[3], row[7]) for row in profile["requests"]] == [(100, 420)]


def test_long_attempts_keep_both_ends_and_count_what_they_leave_out():
    rows = _events(
        *[("message", _claude_usage(f"m{i}", i, 0, 0, 1)) for i in range(MAX_ATTEMPT_POINTS + 10)]
    )
    profile = _profile(rows)
    assert len(profile["requests"]) == MAX_ATTEMPT_POINTS
    assert profile["requests_omitted"] == 10
    assert profile["summary"]["main_requests"] == MAX_ATTEMPT_POINTS + 10
    assert profile["summary"]["peak_prompt_tokens"] == MAX_ATTEMPT_POINTS + 9
    assert profile["requests"][-1][3] == MAX_ATTEMPT_POINTS + 9


# --- the conversation view -----------------------------------------------------


def _job(job_id: str, turn_no: int, *, runtime: str = "claude-code", state: str = "completed"):
    return {
        "job_id": job_id,
        "turn_no": turn_no,
        "created_at": T0 + timedelta(hours=turn_no),
        "runtime": runtime,
        "model": "m",
        "state": state,
        "prompt_chars": 400,
    }


def test_view_orders_turns_and_marks_compaction():
    first = _profile(
        _events(
            ("message", {**_claude_usage("a", 10, 1000, 0, 1), "chars": 400}),
            ("message", {**_claude_usage("b", 10, 60_000, 0, 1), "chars": 400}),
            ("lifecycle", {"phase": "result", "context_windows": {"m": 200_000}}),
        )
    )
    second = _profile(
        _events(
            ("lifecycle", {"phase": "compact_boundary", "compaction": {"trigger": "auto"}}),
            ("message", {**_claude_usage("c", 10, 8_000, 0, 1), "chars": 800}),
            ("message", {**_claude_usage("d", 10, 2_000, 0, 1), "chars": 40}),
        )
    )
    view = assemble_thread_context(
        thread_id="th",
        generated_at=T0,
        jobs=[_job("j1", 1), _job("j2", 2, state="running")],
        attempts=[
            {"attempt_id": 1, "job_id": "j1", "profile": first},
            {"attempt_id": 2, "job_id": "j2", "profile": second},
        ],
    )
    assert [p.prompt_tokens for p in view.requests] == [1010, 60_010, 8_010, 2_010]
    assert view.requests[2].after_compaction is True
    assert view.requests[3].after_compaction is False
    assert view.peak is not None and view.peak.prompt_tokens == 60_010
    compaction = view.compactions[0]
    assert compaction.observed_before == 60_010 and compaction.observed_after == 8_010
    assert view.latest is not None
    assert view.latest.turn_active is True
    assert view.latest.compacted_after is False


def test_view_compares_and_ranks_only_the_requests_whose_size_was_reported():
    rows = [
        ("message", _claude_usage("m1", 0, 0, 0, 1)),
        ("message", _claude_usage("m2", 100, 900, 0, 1)),
        ("lifecycle", {"phase": "compact_boundary", "compaction": {}}),
        ("message", _claude_usage("m3", 0, 0, 0, 1)),
        ("lifecycle", {"phase": "result"}),
    ]
    view = assemble_thread_context(
        thread_id="t",
        generated_at=T0,
        jobs=[_job("j1", 1)],
        attempts=[{"attempt_id": 1, "job_id": "j1", "profile": _profile(_events(*rows))}],
    )
    assert [point.prompt_tokens for point in view.requests] == [None, 1000, None]
    assert [point.delta_tokens for point in view.requests] == [None, None, None]
    assert view.coverage.main_requests == 3
    assert view.peak is not None and view.peak.index == 1
    assert view.latest is not None and view.latest.point.prompt_tokens is None
    [compaction] = view.compactions
    assert (compaction.observed_before, compaction.observed_after) == (1000, None)


def test_view_without_any_reported_size_has_no_peak():
    rows = [("message", _claude_usage("m1", 0, 0, 0, 1)), ("lifecycle", {"phase": "result"})]
    view = assemble_thread_context(
        thread_id="t",
        generated_at=T0,
        jobs=[_job("j1", 1)],
        attempts=[{"attempt_id": 1, "job_id": "j1", "profile": _profile(_events(*rows))}],
    )
    assert view.peak is None
    assert view.latest is not None and view.latest.point.index == 0


def test_view_flags_a_compaction_after_the_latest_request():
    profile = _profile(
        _events(
            ("raw", _codex("thread/tokenUsage/updated", _codex_usage(10, 68_000, 0, 1, 272_000))),
            (
                "raw",
                _codex(
                    "item/completed",
                    {"turnId": "t", "item": {"id": "c", "type": "contextCompaction"}},
                ),
            ),
        )
    )
    view = assemble_thread_context(
        thread_id="th",
        generated_at=T0,
        jobs=[_job("j1", 1, runtime="codex")],
        attempts=[{"attempt_id": 1, "job_id": "j1", "profile": profile}],
    )
    assert view.latest is not None
    assert view.latest.compacted_after is True


def test_view_of_a_conversation_without_observations_is_honestly_empty():
    view = assemble_thread_context(
        thread_id="th",
        generated_at=T0,
        jobs=[_job("j1", 1, runtime="opencode")],
        attempts=[{"attempt_id": 1, "job_id": "j1", "profile": None}],
    )
    assert view.latest is None and view.peak is None
    assert view.requests == [] and view.compactions == []
    assert view.coverage.attempts_observed == 0


def test_a_lifecycle_event_whose_phase_is_no_text_is_passed_over():
    odd = ("lifecycle", {"phase": {"name": "init"}})
    usage = ("message", {**_claude_usage("msg_1", 5, 1300, 50, 12), "chars": 400})

    assert _profile(_events(odd, usage)) == _profile(_events(("lifecycle", {}), usage))


def test_a_number_too_large_for_a_count_is_none():
    def profile(tokens: float) -> dict[str, Any]:
        usage = _claude_usage("msg_1", 5, 1300, 50, 12)
        usage["usage"]["input_tokens"] = tokens
        return _profile(_events(("message", {**usage, "chars": 400})))

    assert profile(2**63) == profile(float("inf")) == profile(-1)
