"""Per-call windows: their rows, their boundary marks, and what the worker accepts.

A member's turn shares its container with its siblings, so a call's row
carries its timing and never a number sampled from the container; the
worker schema refuses one that does.
"""

from __future__ import annotations

import pytest

from cloud_agent.schemas import (
    WorkerProcessObservation,
    WorkerResourcesRequest,
    WorkerToolCallResources,
)
from cloud_agent_host.observe.tool_windows import (
    TOOL_MARK_FILE,
    TOOL_MARK_HELPER,
    TOOL_MARK_SANDBOX_PATH,
    ToolMark,
    ToolMarkReader,
    ToolWindow,
    ToolWindowTracker,
    hook_settings,
    tool_call_rows,
    tool_time_ms,
)


def test_every_call_is_a_row_with_its_timing_and_no_sampled_number():
    """A turn says which calls it made, in order, including one that never returned."""
    windows = [
        ToolWindow("a", "Bash", opened_mono=0.5, closed_mono=4.5),
        ToolWindow("b", "Read", opened_mono=5.0, closed_mono=5.1),
        ToolWindow("c", "Bash", opened_mono=6.0),
    ]
    rows = tool_call_rows(windows)
    assert rows == [
        {
            "call_seq": 1,
            "tool_use_id": "a",
            "tool_name": "Bash",
            "timing_source": "message",
            "duration_ms": 4000,
        },
        {
            "call_seq": 2,
            "tool_use_id": "b",
            "tool_name": "Read",
            "timing_source": "message",
            "duration_ms": 100,
        },
        {
            "call_seq": 3,
            "tool_use_id": "c",
            "tool_name": "Bash",
            "timing_source": "message",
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
        {"process_count": 0, "process_mem_peak_bytes": 10},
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
        {"overlap_n": 2},
        {"measured_span_ms": 1},
        {"cpu_usec_exclusive": 10},
        {"cpu_usec_shared": 10},
        {"mem_peak_exclusive_bytes": 20},
        {"mem_peak_shared_bytes": 20},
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
        {"sampler_version": "shared-member-v1", "mem_peak_bytes": 1},
        {"sampler_version": "shared-member-v1", "net_tx_bytes": 1},
        {"sampler_version": "shared-member-v1", "sample_count": 1},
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


def test_an_unclosed_call_survives_into_the_report():
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    (window,) = tracker.windows()
    assert window.closed_mono is None
    assert not tracker.truncated


def test_parallel_calls_are_reported_in_the_order_they_were_issued():
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "a", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_use", {"id": "b", "name": "Read"}, mono=1.1)
    tracker.observe("tool_result", {"tool_use_id": "b"}, mono=1.2)
    tracker.observe("tool_result", {"tool_use_id": "a"}, mono=4.0)
    assert [w.tool for w in tracker.windows()] == ["Bash", "Read"]


def test_parallel_open_calls_are_bounded_while_the_turn_is_still_running():
    tracker = ToolWindowTracker(limit=3)
    for index in range(10_000):
        tracker.observe(
            "tool_use",
            {"id": f"t{index}", "name": "Read"},
            mono=float(index),
        )

    assert len(tracker.windows()) == 3
    assert tracker.truncated


def test_a_turn_past_the_cap_says_so_rather_than_keeping_a_quiet_prefix():
    tracker = ToolWindowTracker(limit=3)
    for index in range(5):
        tracker.observe("tool_use", {"id": f"t{index}", "name": "Read"}, mono=float(index))
        tracker.observe("tool_result", {"tool_use_id": f"t{index}"}, mono=index + 0.01)
    assert len(tracker.windows()) == 3
    assert tracker.truncated


def test_a_hostile_tool_name_cannot_widen_the_row():
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "x" * 5_000}, mono=1.0)
    (window,) = tracker.windows()
    assert len(window.tool) == 120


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
    assert report.upgraded == 1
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
    assert report.upgraded == 0
    assert window.source == "message"
    assert report.outcomes[0].status == "duplicate"


def test_a_legacy_mark_outside_the_window_it_would_narrow_is_refused():
    """The agent-writable file carries a wall clock: a clock that stepped
    mid-turn must not move a call somewhere it never ran."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)

    report = tracker.apply_marks([ToolMark(0.5, "pre", "t1"), ToolMark(8.0, "post", "t1")])

    (window,) = tracker.windows()
    assert report.upgraded == 0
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
def test_a_legacy_mark_no_window_can_be_measured_against_is_refused_not_raised(stamp, status):
    """Its lag is too far out for a number, so the call stays message-timed."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)

    report = tracker.apply_marks([ToolMark(stamp, "pre", "t1"), ToolMark(8.0, "post", "t1")])

    (window,) = tracker.windows()
    (outcome,) = report.outcomes
    assert report.upgraded == 0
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
    assert report.upgraded == 1
    assert window.source == "exact"
    assert window.duration_ms == 21
    assert (window.opened_guest_ns, window.closed_guest_ns) == (5_000_000_000, 5_021_000_000)
    assert outcome.status == "applied"
    assert (outcome.open_lag_ms, outcome.close_lag_ms) == (50, 99)
    assert (outcome.message_duration_ms, outcome.exact_duration_ms) == (70, 21)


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
    assert report.upgraded == 0
    assert window.source == "message"
    assert window.duration_ms is None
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
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=1.5)

    report = tracker.apply_marks([])

    assert report.counts() == {"no_marks": 1}
    assert report.describe() == (
        "windows=1 applied=0 unknown_calls=0 no_marks=1 "
        "calls=[1:Bash:no_marks:lag=-/-:msg=500ms:exact=-]"
    )


def test_guest_marks_outrank_legacy_marks_for_the_same_call():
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
    assert all(row["timing_source"] == "exact" for row in tool_call_rows([first, second]))


def test_an_unmarked_turn_reports_every_row_as_message_timed():
    """No hooks, no marks, no claim of precision."""
    tracker = ToolWindowTracker()
    tracker.observe("tool_use", {"id": "t1", "name": "Bash"}, mono=1.0)
    tracker.observe("tool_result", {"tool_use_id": "t1"}, mono=9.0)
    (row,) = tool_call_rows(tracker.windows())
    assert row["timing_source"] == "message"


# --- the mark file -----------------------------------------------------------


def test_the_reader_only_takes_marks_written_after_it_was_built(tmp_path):
    """A resident session appends every turn's marks to the same file."""
    path = tmp_path / TOOL_MARK_FILE
    path.write_text("100.0 pre old\n100.5 post old\n")

    reader = ToolMarkReader(str(tmp_path))
    with path.open("a") as handle:
        handle.write("101.0 pre new\n")

    assert [mark.tool_use_id for mark in reader.read()] == ["new"]


def test_the_remote_reader_fences_retained_marks_and_bounds_the_slice():
    """A Docker-owned state layer has the same per-turn append-only fence."""
    content = bytearray(b"100.0 pre old\n")
    reads: list[tuple[int, int]] = []

    def remote_read(offset: int, count: int) -> bytes:
        reads.append((offset, count))
        return bytes(content[offset : offset + count])

    reader = ToolMarkReader(
        None,
        remote_size=lambda: len(content),
        remote_read=remote_read,
    )
    content.extend(b"101.0 pre new\n101.5 post new\n")

    assert [mark.tool_use_id for mark in reader.read()] == ["new", "new"]
    assert reads == [(len(b"100.0 pre old\n"), 1024 * 1024)]


def test_a_failed_remote_fence_never_replays_an_older_turn():
    reads: list[tuple[int, int]] = []

    def remote_size() -> int:
        raise OSError("unreadable")

    def remote_read(offset: int, count: int) -> bytes:
        reads.append((offset, count))
        return b"100.0 pre stale\n100.1 post stale\n"

    reader = ToolMarkReader(
        None,
        remote_size=remote_size,
        remote_read=remote_read,
    )

    assert reader.read() == []
    assert reads == []


def test_a_malformed_mark_is_skipped_not_raised(tmp_path):
    path = tmp_path / TOOL_MARK_FILE
    reader = ToolMarkReader(str(tmp_path))
    path.write_text(
        "not a mark\n"
        "abc pre t1\n"
        "1.0 sideways t1\n"
        "1.0 pre has space\n"
        "1.0 pre t1;rm -rf /\n"
        "1.0 pre good\n"
    )
    assert [mark.tool_use_id for mark in reader.read()] == ["good"]


def test_a_mark_stamped_with_no_time_a_clock_could_read_is_skipped(tmp_path):
    """``float`` reads these too, and a turn must not fail on what the file says."""
    path = tmp_path / TOOL_MARK_FILE
    reader = ToolMarkReader(str(tmp_path))
    path.write_text("nan pre t1\ninf post t1\n-infinity pre t2\n1.0 pre good\n")
    assert [mark.tool_use_id for mark in reader.read()] == ["good"]


def test_no_state_mount_means_no_marks_and_no_error():
    assert ToolMarkReader(None).read() == []


def test_a_missing_mark_file_is_simply_no_marks(tmp_path):
    assert ToolMarkReader(str(tmp_path)).read() == []


# --- the hook the sandbox runs -----------------------------------------------


def test_the_hook_is_passive_by_construction():
    """It execs one fixed helper and cannot fail or block a tool call."""
    settings = hook_settings(TOOL_MARK_SANDBOX_PATH)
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


def test_the_hook_rejects_any_non_platform_mark_path():
    with pytest.raises(ValueError, match="fixed sandbox state"):
        hook_settings("/agent-state/path with spaces.log")


def test_every_hook_carries_a_timeout():
    """A hook without one could hold a tool call for as long as it liked."""
    settings = hook_settings(TOOL_MARK_SANDBOX_PATH)
    for event in ("PreToolUse", "PostToolUse"):
        assert settings["hooks"][event][0]["hooks"][0]["timeout"] == 1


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


def test_a_call_that_never_returned_makes_the_split_unavailable():
    """Zero would count the whole unfinished call as non-tool time."""
    assert tool_time_ms([ToolWindow("a", "Bash", opened_mono=0.0)]) is None


def test_a_turn_with_no_calls_spent_no_time_in_them():
    assert tool_time_ms([]) == 0
