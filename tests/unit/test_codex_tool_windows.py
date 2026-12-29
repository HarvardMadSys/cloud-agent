"""Codex's tool calls: when each ran, and which processes are its own.

Codex announces a command only once its process is running, so the order and the times here are
those of a recorded turn of the pinned release (0.174.0), not of its protocol's description.
"""

from __future__ import annotations

import json
import time
import tomllib

import pytest
from tests.support.turn_clock import MIDNIGHT
from tests.unit.test_guest_observer import _cursor, _event, _snapshot
from tests.unit.test_live_sessions import _codex_turn

from cloud_agent_host.cli_connection import ExactBaseUrl, SubscriptionBaseUrl
from cloud_agent_host.observe.guest_observer import attribute_processes, finish_observation
from cloud_agent_host.observe.tool_windows import (
    ToolMark,
    ToolMarkReader,
    ToolWindowTracker,
    hook_command,
)
from cloud_agent_host.runtimes import CodexRuntime

_FLAGS = "/<session-flags>/config.toml"


def _line(method, **params):
    return json.dumps({"method": method, "params": {"threadId": "thread-a", **params}})


def _hook(method, call_id, *, event="pre-tool-use", order=0, source="sessionFlags", path=_FLAGS):
    run = {
        "id": f"{event}:{order}:{path}:{call_id}",
        "eventName": "preToolUse" if event == "pre-tool-use" else "postToolUse",
        "source": source,
        "sourcePath": path,
        "displayOrder": order,
    }
    return _line(method, turnId="turn-a", run=run)


def _item(method, call_id, **item):
    return _line(method, item={"type": "commandExecution", "id": call_id, **item})


def _observe(turn, tracker, timed_lines):
    """The turn's lines as the sandbox manager reads them, each at its time."""
    events = []
    for mono, line in timed_lines:
        for event in turn.events_for_line(line):
            tracker.observe(event.event_type, event.payload, mono=mono)
            events.append(event)
    return events


def _command(call_id, *, asked, announced, ended):
    return [
        (asked, _hook("hook/started", call_id)),
        (asked + 0.020, _hook("hook/completed", call_id)),
        (announced, _item("item/started", call_id, command="cat file.txt")),
        (ended, _item("item/completed", call_id, exitCode=0, aggregatedOutput="hi")),
        (ended + 0.001, _hook("hook/started", call_id, event="post-tool-use", order=1)),
        (ended + 0.020, _hook("hook/completed", call_id, event="post-tool-use", order=1)),
    ]


def test_a_command_that_ran_before_codex_announced_it_keeps_its_time_and_process(tmp_path):
    """``cat`` started 16 ms before its ``item/started`` and had exited 3 ms before it."""
    _process, turn = _codex_turn(tmp_path)
    tracker = ToolWindowTracker()
    _observe(turn, tracker, _command("call_0", asked=11.100, announced=11.1325, ended=11.1340))
    observation = finish_observation(
        cursor=_cursor(),
        snapshot=_snapshot(),
        payload=b"".join(
            [
                _event(1, "fork", 1_116_500_000, pid=41, tgid=41),
                _event(2, "exit", 1_129_500_000, pid=41, tgid=41),
                # Codex reads the repository itself, before and after the call.
                _event(3, "fork", 1_050_000_000, pid=42, tgid=42),
                _event(4, "fork", 1_200_000_000, pid=43, tgid=43),
            ]
        ),
        truncated=False,
    )

    (window,) = tracker.windows()
    rows, counts = attribute_processes(observation, [window], clock=MIDNIGHT)

    assert (window.source, window.duration_ms) == ("message", 34)
    assert {row["pid"]: row["tool_call_seqs"] for row in rows} == {41: [1], 42: [], 43: []}
    assert counts == {1: 1}


def test_the_marks_of_codex_hooks_make_its_window_exact(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    tracker = ToolWindowTracker()
    _observe(turn, tracker, _command("call_0", asked=11.000, announced=11.0325, ended=11.0340))

    report = tracker.apply_marks(
        [
            ToolMark(11.010, "pre", "call_0", guest_mono_ns=1_010_000_000),
            ToolMark(11.045, "post", "call_0", guest_mono_ns=1_045_000_000),
        ],
        clock_error_s=0.020,
    )

    (window,) = tracker.windows()
    assert (window.source, window.duration_ms) == ("exact", 35)
    assert [outcome.status for outcome in report.outcomes] == ["applied"]


def test_a_command_collected_long_after_it_exited_ends_when_it_exited(tmp_path):
    """Codex runs the post hook of a command left in the background once the model reads it."""
    _process, turn = _codex_turn(tmp_path)
    tracker = ToolWindowTracker()
    _observe(turn, tracker, _command("call_0", asked=11.000, announced=11.200, ended=12.066))

    tracker.apply_marks(
        [
            ToolMark(11.003, "pre", "call_0", guest_mono_ns=1_003_000_000),
            ToolMark(73.608, "post", "call_0", guest_mono_ns=63_608_000_000),
        ],
        clock_error_s=0.004,
    )

    (window,) = tracker.windows()
    assert (window.source, window.duration_ms) == ("exact", 1067)
    assert window.closed_guest_ns == 2_070_000_000


def _file_marks(turn, tracker, *lines):
    """The marks file outside Kata, read as a turn reads it: from where it ended at the start."""
    content = bytearray(b"1.0 pre call_0\n1.0 post call_0\n")
    reader = ToolMarkReader(size=lambda: len(content), read=lambda at, n: bytes(content[at:][:n]))
    now, wall = time.monotonic(), time.time()
    _observe(turn, tracker, _command("call_0", asked=now, announced=now + 0.200, ended=now + 1.0))
    for offset, phase in lines:
        content.extend(f"{wall + offset:.9f} {phase} call_0\n".encode())
    return tracker.apply_marks(reader.read())


@pytest.mark.parametrize("collected", [1.031, 60.0])
def test_file_marks_time_a_command_whose_post_hook_follows_its_result(tmp_path, collected):
    """Codex reports a command's result first, so its last mark is always the later of the two."""
    _process, turn = _codex_turn(tmp_path)
    tracker = ToolWindowTracker()

    report = _file_marks(turn, tracker, (0.100, "pre"), (collected, "post"))

    (window,) = tracker.windows()
    assert [outcome.status for outcome in report.outcomes] == ["applied"]
    assert window.source == "exact"
    assert window.duration_ms == pytest.approx(900, abs=5)


def test_a_file_mark_from_before_codex_was_about_to_run_the_command_is_refused(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    tracker = ToolWindowTracker()

    report = _file_marks(turn, tracker, (-5.0, "pre"), (1.031, "post"))

    assert [outcome.status for outcome in report.outcomes] == ["outside_window"]
    assert tracker.windows()[0].source == "message"


def test_the_platforms_own_hook_runs_are_not_stored(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    events = _observe(
        turn, ToolWindowTracker(), _command("call_0", asked=1.0, announced=1.1, ended=1.2)
    )
    assert [event.event_type for event in events] == [
        "line",
        "line",
        "tool_use",
        "tool_result",
        "line",
        "line",
    ]


def test_a_hook_of_the_repository_stays_in_the_record_and_opens_no_call(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    tracker = ToolWindowTracker()
    path = "/workspace/.codex/config.toml"
    (hook, _use) = _observe(
        turn,
        tracker,
        [
            (1.0, _hook("hook/started", "call_0", source="project", path=path)),
            (2.0, _item("item/started", "call_0", command="ls")),
        ],
    )
    assert hook.event_type == "raw"
    assert tracker.windows()[0].opened_mono == 2.0


@pytest.mark.parametrize("call_id", ["call_0", "functions.exec:0", "a:b:c"])
def test_the_call_a_hook_run_names_is_read_whole(tmp_path, call_id):
    _process, turn = _codex_turn(tmp_path)
    tracker = ToolWindowTracker()
    _observe(
        turn,
        tracker,
        [
            (1.0, _hook("hook/started", call_id)),
            (2.0, _item("item/started", call_id, command="ls")),
        ],
    )
    assert tracker.windows()[0].opened_mono == 1.0


@pytest.mark.parametrize("run", [None, "text", {}, {"source": "sessionFlags"}])
def test_a_hook_run_that_names_no_call_opens_none(tmp_path, run):
    _process, turn = _codex_turn(tmp_path)
    tracker = ToolWindowTracker()
    _observe(
        turn,
        tracker,
        [
            (1.0, _line("hook/started", run=run)),
            (2.0, _item("item/started", "call_0", command="ls")),
        ],
    )
    assert tracker.windows()[0].opened_mono == 2.0


def _overrides(url):
    argv, _env = CodexRuntime().prepare_live(
        workdir="/workspace",
        model="gpt",
        model_base_url=url,
        credential="" if isinstance(url, SubscriptionBaseUrl) else "member-credential",
        session_state_dir="/agent-state/codex-homes/m",
    )
    values = [argv[at + 1] for at, word in enumerate(argv) if word == "-c" and "=" in argv[at + 1]]
    return dict(value.split("=", 1) for value in values)


@pytest.mark.parametrize(
    "url",
    [ExactBaseUrl("https://provider.example/v1"), SubscriptionBaseUrl("https://chatgpt.com")],
)
def test_every_launch_marks_its_tool_calls_with_the_image_helper(url):
    overrides = _overrides(url)
    for event, phase in (("PreToolUse", "pre"), ("PostToolUse", "post")):
        (group,) = tomllib.loads(f"value={overrides[f'hooks.{event}']}")["value"]
        assert group["matcher"] == "^(Bash|mcp__.*)$"
        assert group["hooks"] == [{"type": "command", "command": hook_command(phase), "timeout": 1}]


def test_the_hooks_are_trusted_by_the_hashes_codex_computes():
    """The pinned Codex reported these two hashes, and ``trusted``, for these hooks.

    A changed hook needs new ones, read from the ``hooks/list`` of the pinned release: with a
    wrong hash Codex skips the hook without a word.
    """
    state = tomllib.loads(
        f"value={_overrides(ExactBaseUrl('https://p.example/v1'))['hooks.state']}"
    )
    assert state["value"] == {
        f"{_FLAGS}:pre_tool_use:0:0": {
            "trusted_hash": "sha256:"
            "326d91678670a463907027ae88fcf85bb9d5373b5466902e0b617b1e09711215"
        },
        f"{_FLAGS}:post_tool_use:0:0": {
            "trusted_hash": "sha256:"
            "10e0c7b6f6cf5d5f053530c68cb01d3eeb0d8d4b219c96ba59b793f5d2049f7a"
        },
    }
