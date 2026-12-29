"""What the Context tab says of a conversation: its sizes, its content and what changed it.

What each request carried is read from the database, and so are the tests of that
(``tests/integration/storage/test_conversation_contexts.py``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.context_values import NOON, answer, mark, overview, requests_of, turn

from cloud_agent.context import context_events
from cloud_agent.context.context_events import (
    EVENT_KINDS,
    ContextEvent,
    assemble_context_events,
    event_capabilities,
)
from cloud_agent.context.context_view import ThreadContextView, assemble_thread_context
from cloud_agent.domain.carried_context import Share
from cloud_agent_shared.runtime_catalog import RUNTIME_CATALOG

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.conversation_context import ContextRequest

_COMPACTED = {"compaction": {"trigger": "auto", "pre_tokens": 900, "post_tokens": 80}}


def _view(*args: Any, **known: Any) -> ThreadContextView:
    return assemble_thread_context(overview(*args, **known), generated_at=NOON)


@pytest.mark.parametrize(
    ("answers", "latest", "peak"),
    [
        pytest.param([], None, None, id="no request yet"),
        pytest.param([answer(1, 1), answer(2, 1)], 1, None, id="no size reported"),
        pytest.param([answer(1, 1, 70), answer(2, 1)], 0, 0, id="the last one's size is unknown"),
        pytest.param(
            [answer(1, 1, 90), answer(1, 2, 90), answer(2, 1, 60)], 2, 0, id="two of one size"
        ),
    ],
)
def test_the_latest_is_the_newest_with_a_size_and_the_peak_the_first_of_the_largest(
    answers: Sequence[ContextRequest], latest: int | None, peak: int | None
) -> None:
    view = _view([turn(1, 1), turn(2, 2)], answers)
    assert (view.latest and view.latest.point.index) == latest
    assert (view.peak and view.peak.index) == peak
    assert view.main_requests == len(view.requests) == len(answers)


def test_what_nobody_reported_is_unknown_and_not_zero() -> None:
    turns = [turn(1, 1, totals={1: {"context_window": 200_000}})]
    answers = [
        answer(1, 1, 1_000, cache_read_tokens=600, cache_write_tokens=100, output_tokens=5),
        # Its provider told of no cache, so nothing says how much of the input was new.
        answer(1, 2, 1_300),
        answer(1, 3),
        answer(1, 4, 900, cache_read_tokens=0, context_window=1_000_000),
    ]
    points = _view(turns, answers).requests
    assert [point.prompt_tokens for point in points] == [1_000, 1_300, None, 900]
    assert [point.uncached_input_tokens for point in points] == [300, None, None, 900]
    assert [point.cache_read_tokens for point in points] == [600, None, None, 0]
    assert [point.output_tokens for point in points] == [5, None, None, None]
    # The change is known only between two known sizes.
    assert [point.delta_tokens for point in points] == [None, 300, None, None]
    assert [point.context_window for point in points] == [200_000] * 3 + [1_000_000]


def test_a_size_from_before_a_compaction_is_marked_as_older() -> None:
    turns = [turn(1, 1), turn(2, 2, state="running")]
    compaction = mark(2, 5, "compact_boundary", tokens=20)
    after = _view(turns, [answer(1, 1, 900), answer(2, 6, 80)], [compaction])
    assert after.latest is not None
    assert (after.latest.compacted_after, after.latest.turn_active) == (False, True)
    assert [point.after_compaction for point in after.requests] == [False, True]
    # The request that followed has not said how large it is, so the older size is shown.
    for answers in ([answer(1, 1, 900)], [answer(1, 1, 900), answer(2, 6)]):
        latest = _view(turns, answers, [compaction]).latest
        assert latest is not None
        assert (latest.point.prompt_tokens, latest.compacted_after) == (900, True)


def test_the_content_is_that_of_the_attempts_that_the_turns_kept() -> None:
    totals = {
        1: {"recorded": {"assistant": Share(1_000, 9)}, "texts_cut": True, "subagent_requests": 4},
        2: {
            "recorded": {
                "assistant": Share(30, 2),
                "inject": Share(5, 1),
                "platform_inject": Share(7, 3),
            },
            "subagent_requests": 1,
        },
        3: {"recorded": {"tool_results": Share(500, 6)}},
    }
    turns = [
        turn(1, 3, totals=totals, copied=True),
        turn(2, 1, 2, totals=totals),
        turn(3, prompt_tokens=20),
    ]
    answers = [answer(3, 1, 5), answer(1, 1, 5), answer(2, 1, 5), answer(2, 2, 5)]
    prefix = {
        "fp": "main",
        "system": {"chars": 80, "ascii": 80, "cjk": 0, "parts": 2},
        "tools": {"chars": 400, "ascii": 400, "cjk": 0, "count": 3},
    }
    for prefixes, measured in (
        ([], {}),
        ([prefix], {"system_prompt": (20, 2), "tool_schemas": (100, 3)}),
    ):
        view = _view(turns, answers, prefixes=prefixes)
        recorded = view.recorded
        # Neither the retried attempt nor the turn that the fork copied, and each prompt once.
        assert {share.key: (share.tokens, share.items) for share in recorded.shares} == {
            "user": (30, 2),
            "assistant": (30, 2),
            "inject": (12, 4),
            **measured,
        }
        assert recorded.total_tokens == sum(share.tokens for share in recorded.shares)
        assert recorded.not_recorded == ([] if measured else ["system_prompt", "tool_schemas"])
        assert (recorded.turns, recorded.truncated) == (2, False)
    # Every attempt's requests were made, also those of the one that was retried.
    assert [each.requests for each in view.turns] == [1, 3, 0]
    assert (view.main_requests, view.subagent_requests) == (4, 5)


def _said(event: ContextEvent) -> dict[str, Any]:
    """What an event says, without what is the same for all."""
    return event.model_dump(
        exclude={"at", "copied", "superseded", "job_id"}, exclude_none=True, exclude_defaults=True
    )


def test_what_changed_the_context_is_told_in_order_with_the_request_after_it() -> None:
    turns = [turn(1, 1, 2, model="small"), turn(2, 3, model="large", copied=True)]
    answers = [
        answer(1, 2, 100),
        answer(2, 3, 900, model="small"),
        answer(2, 6, 80, model="tiny"),
        answer(3, 1, 200),
    ]
    marks = [
        mark(1, 1, "platform_memory", tokens=9, items=2, names=["notes", 7, "x" * 300]),
        mark(2, 1, "context_injection", tokens=4, source="hook", label=" SessionStart ", chars=16),
        mark(2, 4, "context_prune", source="opencode_prune", tool="Read", chars=5_000),
        mark(2, 5, "compact_boundary", **_COMPACTED),
        mark(2, 7, "EnterPlanMode"),
        # The CLI's report of its context is none of these events.
        mark(2, 8, "context_usage", snapshot={"status": "ok"}),
    ]
    view = _view(turns, answers, marks)
    here = {"turn_no": 1}
    assert [_said(event) for event in view.events] == [
        here
        | {"kind": "injection", "source": "platform_memory", "span_id": "1:1", "next_request": 0}
        | {"items": 2, "names": ["notes", "x" * 120], "chars": 36, "tokens": 9},
        here
        | {"kind": "injection", "source": "hook", "span_id": "2:1", "next_request": 1}
        | {"label": "SessionStart", "chars": 16, "tokens": 4},
        # How much a prune took away is told in characters, and nobody estimated the tokens.
        here
        | {"kind": "prune", "source": "opencode_prune", "span_id": "2:4", "next_request": 2}
        | {"label": "Read", "chars": 5_000},
        # The CLI's own sizes, apart from those of the requests around it.
        here
        | {"kind": "compaction", "source": "cli_compact_boundary", "span_id": "2:5"}
        | {"label": "auto", "before_tokens": 900, "after_tokens": 80, "tokens": -820}
        | {"observed_before": 900, "observed_after": 80, "next_request": 2},
        here
        | {"kind": "model_switch", "source": "request_usage", "span_id": "2:6", "next_request": 2}
        | {"from_value": "small", "to_value": "tiny"},
        here
        | {"kind": "mode", "source": "claude_plan_tool", "span_id": "2:7", "next_request": 3}
        | {"to_value": "plan_entered"},
        {"turn_no": 2, "kind": "model_switch", "source": "turn_settings", "next_request": 3}
        | {"from_value": "small", "to_value": "large"},
    ]
    # What a retry replaced is listed and marked, and does not count.
    assert [event.superseded for event in view.events] == [True] + [False] * 6
    assert [event.copied for event in view.events] == [False] * 6 + [True]
    assert view.event_counts == dict.fromkeys(EVENT_KINDS, 1) | {"model_switch": 2}


def test_a_smaller_request_alone_is_no_compaction() -> None:
    view = _view([turn(1, 1)], [answer(1, 1, 900), answer(1, 2, 80)])
    assert (view.events, view.requests[1].after_compaction) == ([], False)
    assert view.requests[1].delta_tokens == -820


def test_a_compaction_without_sizes_has_none() -> None:
    marks = [
        mark(1, 1, "compact_boundary"),
        mark(1, 2, "compact_boundary", compaction={"pre_tokens": 900, "post_tokens": True}),
    ]
    first, second = _view([turn(1, 1)], [], marks).events
    assert (first.before_tokens, first.after_tokens, first.tokens) == (None, None, None)
    assert (second.before_tokens, second.after_tokens, second.tokens) == (900, None, None)
    assert (second.observed_before, second.observed_after, second.next_request) == (None,) * 3


def test_a_compaction_is_named_by_what_its_runtime_reports() -> None:
    sources = {
        runtime.name: _view(
            [turn(1, 1, runtime=runtime.name)], [], [mark(1, 1, "compaction_start")]
        )
        .events[0]
        .source
        for runtime in RUNTIME_CATALOG
    }
    told = {name: source for name, source in sources.items() if source != "cli_compact_boundary"}
    assert told == {
        "codex": "codex_context_compaction",
        "kilo": "opencode_session_compacted",
        "opencode": "opencode_session_compacted",
    }


def test_a_mode_is_told_of_only_when_it_changes() -> None:
    def begins(attempt_id: int, mode: Any) -> Any:
        return mark(attempt_id, 1, "init", permission_mode=mode)

    turns = [turn(1, 1), turn(2, 2, 3), turn(3, 4), turn(4, 5)]
    marks = [begins(1, "default"), begins(2, "plan"), begins(3, "default"), begins(4, None)]
    assert _view(turns, [], marks).events == []
    [event] = _view(turns, [], [*marks, begins(5, "plan")]).events
    assert (event.from_value, event.to_value, event.turn_no) == ("default", "plan", 4)


def test_a_change_of_the_model_is_of_the_turns_settings_or_of_one_request() -> None:
    # A turn or an answer that names no model says nothing of a change.
    turns = [
        turn(1, 1, model=None),
        turn(2, 2, model="a"),
        turn(3, 3, model=None),
        turn(4, 4, model="b"),
    ]
    answers = [
        answer(2, 1, 5, model="x"),
        answer(2, 2, 5),
        answer(2, 3, 5, model="y"),
        answer(2, 4, 5, model="y"),
        # Every attempt starts over: which model it runs on is the turn's setting.
        answer(3, 1, 5, model="x"),
        answer(4, 1, 5, model="z"),
    ]
    events = _view(turns, answers).events
    assert [(e.source, e.turn_no, e.from_value, e.to_value, e.next_request) for e in events] == [
        ("request_usage", 2, "x", "y", 2),
        ("turn_settings", 4, "a", "b", 5),
    ]


def test_a_change_before_the_listed_requests_names_no_request_after_it() -> None:
    turns = [turn(1, 1, model="a"), turn(2, 2, model="b"), turn(3, 3, model="b")]
    answers = [answer(1, 1, 900), answer(1, 3, 80), answer(2, 1, 70), answer(3, 2, 60)]
    marks = [mark(1, 2, "compact_boundary"), mark(3, 1, "platform_memory", tokens=9)]
    requests = requests_of(turns, answers, marks, listed={3})
    events, _, _ = assemble_context_events(requests, marks)
    assert [(e.kind, e.observed_before, e.observed_after, e.next_request) for e in events] == [
        ("compaction", None, None, None),
        ("model_switch", None, None, None),
        ("injection", None, None, 3),
    ]


def test_too_many_changes_leave_the_newest_and_every_compaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(context_events, "MAX_VIEW_EVENTS", 3)
    names = ("platform_memory", "compact_boundary", "platform_memory", "platform_skill")
    marks = [mark(1, no, name, tokens=1) for no, name in enumerate(names * 2, start=1)]
    view = _view([turn(1, 1)], [], marks)
    assert [event.span_id for event in view.events] == ["1:2", "1:6", "1:7", "1:8"]
    assert view.events_omitted == 4
    assert (view.event_counts["injection"], view.event_counts["compaction"]) == (6, 2)


def test_every_runtime_says_which_changes_it_cannot_show_and_why() -> None:
    names = [runtime.name for runtime in RUNTIME_CATALOG]
    told = event_capabilities([*names, "unknown"])
    assert [(each.runtime, each.kind) for each in told] == [
        (name, kind) for name in (*names, "unknown") for kind in EVENT_KINDS
    ]
    assert all(each.reason for each in told if each.support != "reported")
    view = _view([turn(1, runtime="codex"), turn(2, runtime=None), turn(3, runtime="codex")])
    shown = [each.runtime for each in view.event_capabilities if each.kind == "mode"]
    assert shown == ["codex", "unknown"]
