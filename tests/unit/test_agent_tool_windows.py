"""Per-call windows: their rows, their boundary marks, and what the worker accepts.

A member's turn shares its container with its siblings, so a call's row
carries its timing and never a number sampled from the container; the
worker schema refuses one that does.
"""

from __future__ import annotations

import pytest
from tests.support.turn_clock import MIDNIGHT

from cloud_agent.schemas.resources import (
    WorkerProcessObservation,
    WorkerResourcesRequest,
    WorkerToolCallResources,
)
from cloud_agent_host.observe import tool_windows
from cloud_agent_host.observe.tool_windows import (
    MAX_TOOL_CALLS,
    TOOL_MARK_HELPER,
    ToolMark,
    ToolMarkReader,
    ToolWindow,
    ToolWindowTracker,
    hook_settings,
    tool_call_rows,
    tool_time_ms,
)
from cloud_agent_shared.event_payloads import TRUNCATION_NOTICE


def test_every_call_is_a_row_with_its_timing_and_no_sampled_number():
    """A turn says which calls it made, in order, including one that never returned."""
    windows = [
        ToolWindow("a", "Bash", opened_mono=0.5, closed_mono=4.5),
        ToolWindow("b", "Read", opened_mono=5.0, closed_mono=5.1),
        ToolWindow("c", "Bash", opened_mono=6.0),
    ]
    rows = tool_call_rows(windows, clock=MIDNIGHT)
    assert rows == [
        {
            "call_seq": 1,
            "tool_use_id": "a",
            "tool_name": "Bash",
            "timing_source": "message",
            "started_at": "2026-01-01T00:00:00.500000+00:00",
            "duration_ms": 4000,
        },
        {
            "call_seq": 2,
            "tool_use_id": "b",
            "tool_name": "Read",
            "timing_source": "message",
            "started_at": "2026-01-01T00:00:05.000000+00:00",
            "duration_ms": 100,
        },
        {
            "call_seq": 3,
            "tool_use_id": "c",
            "tool_name": "Bash",
            "timing_source": "message",
            "started_at": "2026-01-01T00:00:06.000000+00:00",
            "duration_ms": None,
        },
    ]
    # Every row is what the worker accepts.
    assert [WorkerToolCallResources(**row).call_seq for row in rows] == [1, 2, 3]


_CALL = {"call_seq": 1, "tool_use_id": "toolu_1", "tool_name": "Bash"}


@pytest.mark.parametrize(
    "overrides",
    [
        # Exit-accounted numbers need a process to have been accounted.
        {"process_count": 0, "process_cpu_usec": 10},
        {"process_count": 0, "process_resources_partial": True},
    ],
)
def test_the_worker_schema_refuses_false_per_call_precision(overrides):
    with pytest.raises(ValueError):
        WorkerToolCallResources(**{**_CALL, **overrides})
    assert WorkerToolCallResources(**_CALL).process_count == 0


@pytest.mark.parametrize(
    "sampled",
    [
        {"sample_count": 2},
        {"cpu_usec_exclusive": 10},
    ],
)
def test_the_worker_schema_refuses_a_number_sampled_from_the_container(sampled):
    """Siblings share the container, so no call is charged its counters."""
    with pytest.raises(ValueError):
        WorkerToolCallResources(**{**_CALL, **sampled})


def test_a_process_that_has_not_exited_cannot_carry_exit_counters():
    values = {
        "process_seq": 1,
        "uid": 11001,
        "pid": 412,
        "tgid": 412,
        "comm": "tiny",
        "started_offset_ms": 12,
        "observed_fork": True,
        "observed_exit": False,
        "cpu_usec": 15_000,
    }
    with pytest.raises(ValueError):
        WorkerProcessObservation(**values)
    assert WorkerProcessObservation(**{**values, "observed_exit": True}).cpu_usec == 15_000


def test_the_worker_schema_takes_a_process_that_touched_every_call_the_runner_keeps():
    """The runner keeps at most MAX_TOOL_CALLS calls, and one process may touch them all."""
    seqs = list(range(1, MAX_TOOL_CALLS + 1))
    process = WorkerProcessObservation(
        process_seq=1, uid=0, pid=2, tgid=2, comm="sh", started_offset_ms=0, tool_call_seqs=seqs
    )
    assert process.tool_call_seqs == seqs


@pytest.mark.parametrize(
    "payload",
    [
        {
            "tool_calls_truncated": True,
            "tool_time_ms": 10,
        },
        {
            "tool_calls": [
                {
                    "call_seq": 1,
                    "tool_use_id": "toolu_1",
                    "tool_name": "Bash",
                    "duration_ms": None,
                }
            ],
            "tool_time_ms": 10,
        },
        {
            "process_observer": "kata-guest-ebpf-v1",
            "process_observation_complete": True,
            "process_events_lost": 1,
        },
        {
            "tool_calls": [
                {
                    "call_seq": 1,
                    "tool_use_id": "toolu_1",
                    "tool_name": "Bash",
                    "process_count": 1,
                }
            ],
        },
    ],
)
def test_the_worker_rollup_refuses_completeness_without_evidence(payload):
    with pytest.raises(ValueError):
        WorkerResourcesRequest(sampler_version="shared-member-v1", **payload)
    assert WorkerResourcesRequest(sampler_version="shared-member-v1").tool_calls == []


@pytest.mark.parametrize(
    "payload",
    [
        # Another sampler's shape, and any container counter or coverage.
        {"sampler_version": "2"},
        {"sampler_version": "shared-member-v1", "cpu_usec": 1},
        {"sampler_version": "shared-member-v1", "coverage": 1.0},
    ],
)
def test_the_worker_rollup_takes_only_the_shared_member_shape(payload):
    with pytest.raises(ValueError):
        WorkerResourcesRequest(**payload)


# --- the tracker -------------------------------------------------------------


def test_the_tracker_pairs_a_result_to_its_call():
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("message", {"text": "thinking"}, mono=1.5)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=3.0)
    (window,) = tracker.windows()
    assert window.tool == "Bash"
    assert window.duration_ms == 2_000


def test_a_result_with_no_matching_call_is_ignored():
    """Pairing on the id is what keeps one call's time off another's row."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_result", {"tool_use_id": "nobody"}, mono=3.0)
    assert tracker.windows() == []


def test_concurrent_duplicate_ids_drop_both_ambiguous_calls():
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "same", "name": "first"}, mono=1.0)
    tracker.observe("tool_use", {"id": "same", "name": "second"}, mono=2.0)
    tracker.observe("tool_result", {"tool_use_id": "same"}, mono=3.0)

    assert tracker.windows() == []
    assert tracker.truncated


def test_a_call_without_an_id_is_not_tracked_at_all():
    """It could only ever be reported unfinished, which would be a lie."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": ""}, mono=2.0)
    assert tracker.windows() == []


def test_parallel_calls_are_reported_in_the_order_they_were_issued():
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "a", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_use", {"id": "b", "name": "Read"}, mono=1.1)
    tracker.observe("tool_result", {"tool_use_id": "b"}, mono=1.2)
    tracker.observe("tool_result", {"tool_use_id": "a"}, mono=4.0)
    assert [w.tool for w in tracker.windows()] == ["Bash", "Read"]


def test_parallel_open_calls_are_bounded_while_the_turn_is_still_running(monkeypatch):
    monkeypatch.setattr(tool_windows, "MAX_TOOL_CALLS", 3)
    tracker = ToolWindowTracker()
    for index in range(10):
        tracker.observe(
            "tool_use",
            {"id": f"t{index}", "name": "Read"},
            mono=float(index),
        )

    assert len(tracker.windows()) == 3
    assert tracker.truncated


def test_a_turn_past_the_cap_says_so_rather_than_keeping_a_quiet_prefix(monkeypatch):
    monkeypatch.setattr(tool_windows, "MAX_TOOL_CALLS", 3)
    tracker = ToolWindowTracker()
    for index in range(5):
        tracker.observe("tool_use", {"id": f"t{index}", "name": "Read"}, mono=float(index))
        tracker.observe("tool_result", {"tool_use_id": f"t{index}"}, mono=index + 0.01)
    assert len(tracker.windows()) == 3
    assert tracker.truncated


def test_a_hostile_tool_name_cannot_widen_the_window():
    """The runner cuts the row's name to 120 characters itself, once it has masked it."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "x" * 5_000}, mono=1.0)
    (window,) = tracker.windows()
    assert window.tool == "x" * 480 + TRUNCATION_NOTICE


@pytest.mark.parametrize(
    ("name", "logged"),
    [
        ("mcp__docs__search", "mcp__docs__search"),
        ("curl -H 'X-Key: made-up' https://example.com", "tool"),
        ("Bash\ntool marks thread=other", "tool"),
        ("x" * 5_000, "tool"),
    ],
    ids=["tool", "command", "second_line", "hostile"],
)
def test_the_log_shows_a_tools_name_and_no_command(name, logged):
    """An ACP agent names a call after its command, and nothing masks the log."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": name}, mono=1.0)

    assert f"calls=[1:{logged}:no_marks:" in tracker.apply_marks([]).describe()


def test_a_tool_id_too_large_for_the_wire_is_not_retained():
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "x" * 201, "name": "Read"}, mono=1.0)

    assert tracker.windows() == []
    assert tracker.truncated


# --- hook marks: the exact windows -------------------------------------------


def test_marks_narrow_a_window_and_label_it_exact():
    """The upgrade: the sandbox's own boundaries replace the outside bracket."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)

    report = tracker.apply_marks([ToolMark(2.0, "pre", "t1"), ToolMark(8.0, "post", "t1")])

    (window,) = tracker.windows()
    (outcome,) = report.outcomes
    assert window.source == "exact"
    assert window.duration_ms == 6_000
    assert outcome.status == "applied"
    assert (outcome.open_lag_ms, outcome.close_lag_ms) == (-1000, 1000)
    assert (outcome.message_duration_ms, outcome.exact_duration_ms) == (8_000, 6_000)


def test_duplicate_marks_do_not_claim_an_ambiguous_exact_window():
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)

    report = tracker.apply_marks(
        [
            ToolMark(2.0, "pre", "t1"),
            ToolMark(3.0, "pre", "t1"),
            ToolMark(8.0, "post", "t1"),
        ]
    )

    (window,) = tracker.windows()
    assert window.source == "message"
    assert report.outcomes[0].status == "duplicate"


def test_a_file_mark_outside_the_window_it_would_narrow_is_refused():
    """The agent-writable file carries a wall clock: a clock that stepped
    mid-turn must not move a call somewhere it never ran."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)

    report = tracker.apply_marks([ToolMark(0.5, "pre", "t1"), ToolMark(8.0, "post", "t1")])

    (window,) = tracker.windows()
    assert window.source == "message"
    assert window.opened_mono == 1.0
    assert report.outcomes[0].status == "outside_window"


@pytest.mark.parametrize(
    ("stamp", "status"),
    [
        (float("nan"), "outside_window"),
        (float("inf"), "misordered"),
        (float("-inf"), "outside_window"),
        (1e306, "misordered"),
    ],
)
def test_a_file_mark_no_window_can_be_measured_against_is_refused_not_raised(stamp, status):
    """Its lag is too far out for a number, so the call stays message-timed."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)

    report = tracker.apply_marks([ToolMark(stamp, "pre", "t1"), ToolMark(8.0, "post", "t1")])

    (window,) = tracker.windows()
    (outcome,) = report.outcomes
    assert window.source == "message"
    assert (outcome.status, outcome.open_lag_ms, outcome.close_lag_ms) == (status, None, 1000)


def test_guest_marks_are_taken_even_when_the_message_arrived_after_the_call_ran():
    """The pipe, not the clock: a 21 ms call can run and finish before the
    sandbox manager reads the line announcing it. Guest marks are fenced by the
    observer, so the message bracket is diagnostics, never a bound."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Read"}, mono=1.050)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=1.120)

    report = tracker.apply_marks(
        [
            ToolMark(1.000, "pre", "t1", guest_mono_ns=5_000_000_000),
            ToolMark(1.021, "post", "t1", guest_mono_ns=5_021_000_000),
        ]
    )

    (window,) = tracker.windows()
    (outcome,) = report.outcomes
    assert window.source == "exact"
    assert window.duration_ms == 21
    assert (window.opened_guest_ns, window.closed_guest_ns) == (5_000_000_000, 5_021_000_000)
    assert outcome.status == "applied"
    assert (outcome.open_lag_ms, outcome.close_lag_ms) == (50, 99)
    assert (outcome.message_duration_ms, outcome.exact_duration_ms) == (70, 21)


def _marked_call(*, closed: float, post: float, clock_error_s: float = 0.0):
    """One call announced at 1.0, marked from 1.5 to ``post`` on a guest clock 1 s behind."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=closed)
    report = tracker.apply_marks(
        [
            ToolMark(1.5, "pre", "t1", guest_mono_ns=500_000_000),
            ToolMark(post, "post", "t1", guest_mono_ns=round((post - 1) * 1_000_000_000)),
        ],
        clock_error_s=clock_error_s,
    )
    return tracker.windows()[0], report.outcomes[0]


def test_a_post_mark_later_than_the_result_ends_the_call_at_its_result():
    """A CLI may run its post hook only when the model collects a finished command's output."""
    window, outcome = _marked_call(closed=2.5, post=60.0, clock_error_s=0.25)
    assert (window.source, window.duration_ms) == ("exact", 1250)
    assert (window.closed_mono, window.closed_guest_ns) == (2.75, 1_750_000_000)
    # How late the mark itself was stays in the diagnosis.
    assert (outcome.status, outcome.close_lag_ms) == ("applied", -57_500)


def test_a_post_mark_the_clock_error_explains_is_taken_as_it_is():
    window, _outcome = _marked_call(closed=2.5, post=2.625, clock_error_s=0.25)
    assert (window.closed_mono, window.closed_guest_ns) == (2.625, 1_625_000_000)


def test_a_file_mark_after_the_result_is_refused_unless_its_cli_marks_that_late():
    """Claude Code reports a result after its hook, so a later mark there is a stepped clock."""
    marks = [ToolMark(1.5, "pre", "t1"), ToolMark(4.0, "post", "t1")]
    for lines, status, source, duration_ms in (
        ([], "outside_window", "message", 1500),
        ([{"starting_tool_use_id": "t1"}], "applied", "exact", 1000),
    ):
        tracker = ToolWindowTracker()
        for payload in lines:
            tracker.observe("line", payload, mono=1.0)
        tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
        tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=2.5)

        report = tracker.apply_marks(marks, clock_error_s=9.0)

        (window,) = tracker.windows()
        assert report.outcomes[0].status == status
        assert (window.source, window.duration_ms) == (source, duration_ms)


def test_a_call_that_ended_before_its_pre_mark_keeps_its_message_window():
    window, outcome = _marked_call(closed=1.25, post=60.0)
    assert (window.source, window.duration_ms) == ("message", 250)
    assert outcome.status == "misordered"


def test_a_call_opens_when_it_was_about_to_run_if_its_cli_said_so():
    tracker = ToolWindowTracker()
    tracker.observe("line", {"starting_tool_use_id": "t1"}, mono=1.0)
    tracker.observe("line", {}, mono=1.1)
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.5)
    tracker.observe("tool_use", {"id": "t2", "name": "Bash"}, mono=1.6)
    assert [window.opened_mono for window in tracker.windows()] == [1.0, 1.6]


def test_calls_that_never_open_after_their_start_are_kept_up_to_a_bound(monkeypatch):
    monkeypatch.setattr(tool_windows, "MAX_TOOL_CALLS", 2)
    tracker = ToolWindowTracker()
    for index in range(3):
        tracker.observe("line", {"starting_tool_use_id": f"t{index}"}, mono=float(index))
    tracker.observe("line", {"starting_tool_use_id": "x" * 1000}, mono=3.0)
    assert tracker._starting == {"t0": 0.0, "t1": 1.0}


def test_half_a_pair_of_marks_leaves_the_call_alone():
    """Both boundaries or neither; a one-sided window is not a measurement."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)

    report = tracker.apply_marks([ToolMark(2.0, "pre", "t1")])

    assert tracker.windows()[0].source == "message"
    assert report.outcomes[0].status == "unpaired"


def test_a_misordered_pair_is_refused_and_named():
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)

    report = tracker.apply_marks(
        [
            ToolMark(3.0, "pre", "t1", guest_mono_ns=3_000_000_000),
            ToolMark(2.0, "post", "t1", guest_mono_ns=2_000_000_000),
        ]
    )

    assert tracker.windows()[0].source == "message"
    assert report.outcomes[0].status == "misordered"
    assert report.outcomes[0].exact_duration_ms is None


def test_a_call_the_turn_never_closed_keeps_its_open_row():
    """A cancel or timeout mid-call: the sandbox may still have seen the
    call finish, and the log says so, but the row stays the record of a
    result the sandbox manager never received."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)

    report = tracker.apply_marks(
        [
            ToolMark(1.2, "pre", "t1", guest_mono_ns=1_200_000_000),
            ToolMark(1.9, "post", "t1", guest_mono_ns=1_900_000_000),
        ]
    )

    (window,) = tracker.windows()
    (outcome,) = report.outcomes
    assert window.source == "message"
    assert window.closed_mono is None
    assert window.duration_ms is None
    assert not tracker.truncated
    assert outcome.status == "call_open"
    assert outcome.exact_duration_ms == 700
    assert outcome.close_lag_ms is None
    assert tool_time_ms(tracker.windows()) is None


def test_marks_for_a_call_the_stream_never_announced_are_counted_not_applied():
    """Duplicate ids are tombstoned by the tracker; their hooks still fire."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "dup", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_use", {"id": "dup", "name": "Bash"}, mono=1.1)
    tracker.observe("tool_use", {"id": "kept", "name": "Read"}, mono=1.2)
    tracker.observe("tool_result", {"tool_use_id": "kept"}, mono=1.3)

    report = tracker.apply_marks(
        [
            ToolMark(1.01, "pre", "dup", guest_mono_ns=1_010_000_000),
            ToolMark(1.05, "post", "dup", guest_mono_ns=1_050_000_000),
            ToolMark(1.21, "pre", "kept", guest_mono_ns=1_210_000_000),
            ToolMark(1.25, "post", "kept", guest_mono_ns=1_250_000_000),
            ToolMark(1.26, "post", "subagent", guest_mono_ns=1_260_000_000),
        ]
    )

    assert tracker.truncated
    assert [window.tool_use_id for window in tracker.windows()] == ["kept"]
    assert report.unknown_calls == 3
    assert [outcome.status for outcome in report.outcomes] == ["applied"]
    assert report.outcomes[0].call_seq == 1


def test_an_unmarked_call_is_reported_as_such():
    """No hooks, no marks, no claim of precision."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=1.5)
    (row,) = tool_call_rows(tracker.windows(), clock=MIDNIGHT)
    assert row["timing_source"] == "message"

    report = tracker.apply_marks([])

    assert report.describe() == (
        "windows=1 applied=0 unknown_calls=0 no_marks=1 "
        "calls=[1:Bash:no_marks:lag=-/-:msg=500ms:exact=-]"
    )


def test_guest_marks_outrank_file_marks_for_the_same_call():
    """Where the observer spoke, the agent-writable file is not consulted."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)

    report = tracker.apply_marks(
        [
            ToolMark(2.0, "pre", "t1"),
            ToolMark(8.0, "post", "t1"),
            ToolMark(0.5, "pre", "t1", guest_mono_ns=500_000_000),
            ToolMark(0.9, "post", "t1", guest_mono_ns=900_000_000),
        ]
    )

    (window,) = tracker.windows()
    assert report.outcomes[0].status == "applied"
    assert window.duration_ms == 400
    assert window.opened_guest_ns == 500_000_000


def test_exact_marks_narrow_parallel_calls_to_what_actually_ran():
    """Why the hooks are worth their 0.6 ms: a third of production's calls
    overlap at message level. Narrowed to what actually ran, the same two
    calls no longer overlap, and their rows say their timing is exact."""
    tracker = ToolWindowTracker()
    # One assistant message announcing both calls: identical message windows.
    tracker.observe("tool_use", {"id": "a", "name": "Bash"}, mono=0.0)
    tracker.observe("tool_use", {"id": "b", "name": "Bash"}, mono=0.0)
    tracker.observe("tool_result", {"tool_use_id": "a"}, mono=12.0)
    tracker.observe("tool_result", {"tool_use_id": "b"}, mono=12.0)
    before = tracker.windows()
    assert [(w.opened_mono, w.closed_mono) for w in before] == [(0.0, 12.0), (0.0, 12.0)]

    tracker.apply_marks(
        [
            ToolMark(0.5, "pre", "a"),
            ToolMark(5.0, "post", "a"),
            ToolMark(6.0, "pre", "b"),
            ToolMark(11.5, "post", "b"),
        ]
    )
    first, second = tracker.windows()

    assert first.closed_mono is not None and first.closed_mono <= second.opened_mono
    assert all(
        row["timing_source"] == "exact" for row in tool_call_rows([first, second], clock=MIDNIGHT)
    )


# --- the mark file -----------------------------------------------------------


def _reader(content: bytearray, reads: list[tuple[int, int]] | None = None) -> ToolMarkReader:
    def read(offset: int, count: int) -> bytes:
        if reads is not None:
            reads.append((offset, count))
        return bytes(content[offset : offset + count])

    return ToolMarkReader(size=lambda: len(content), read=read)


def test_the_reader_only_takes_marks_written_after_it_was_built():
    """A resident session appends every turn's marks to the same file."""
    content = bytearray(b"100.0 pre old\n")
    reads: list[tuple[int, int]] = []
    reader = _reader(content, reads)
    content.extend(b"101.0 pre new\n101.5 post new\n")

    assert [mark.tool_use_id for mark in reader.read()] == ["new", "new"]
    assert reads == [(len(b"100.0 pre old\n"), 1024 * 1024)]


def test_a_failed_fence_never_replays_an_older_turn():
    def unreadable() -> int:
        raise OSError("unreadable")

    reader = ToolMarkReader(size=unreadable, read=lambda *_args: pytest.fail("read unfenced"))

    assert reader.read() == []


@pytest.mark.parametrize(
    "line",
    [
        "not a mark",
        "abc pre t1",
        "1.0 sideways t1",
        "1.0 pre has space",
        "1.0 pre t1;rm -rf /",
        # ``float`` reads these too, and a turn must not fail on what the file says.
        "nan pre t1",
        "inf post t1",
        "-infinity pre t2",
    ],
)
def test_a_malformed_mark_is_skipped_not_raised(line):
    content = bytearray()
    reader = _reader(content)
    content.extend(f"{line}\n1.0 pre good\n".encode())

    assert [mark.tool_use_id for mark in reader.read()] == ["good"]


# --- the hook the sandbox runs -----------------------------------------------


def test_the_hook_is_passive_by_construction():
    """It execs one fixed helper and cannot fail or block a tool call.

    Every hook carries a timeout: one without could hold a tool call for as
    long as it liked.
    """
    settings = hook_settings()
    for event in ("PreToolUse", "PostToolUse"):
        assert settings["hooks"][event][0]["hooks"][0]["timeout"] == 1
    commands = [
        entry["hooks"][0]["command"]
        for entry in (*settings["hooks"]["PreToolUse"], *settings["hooks"]["PostToolUse"])
    ]
    assert len(commands) == 2
    for command in commands:
        assert command.endswith("exit 0")
        assert f"exec {TOOL_MARK_HELPER}" in command
        assert "/agent-state/tool-marks.log" in command
        assert "$(" not in command
        assert "sed" not in command
        assert "date" not in command
        assert "rm " not in command
    assert " pre " in commands[0] and " post " in commands[1]


# --- where the turn's time went ----------------------------------------------


def test_tool_time_is_the_union_so_it_cannot_exceed_the_turn():
    """Summing parallel calls produces more tool time than there was time."""
    windows = [
        ToolWindow("a", "Bash", opened_mono=0.0, closed_mono=10.0),
        ToolWindow("b", "Bash", opened_mono=2.0, closed_mono=6.0),
    ]
    assert tool_time_ms(windows) == 10_000


def test_serial_calls_add_up():
    windows = [
        ToolWindow("a", "Bash", opened_mono=0.0, closed_mono=2.0),
        ToolWindow("b", "Bash", opened_mono=5.0, closed_mono=6.0),
    ]
    assert tool_time_ms(windows) == 3_000
