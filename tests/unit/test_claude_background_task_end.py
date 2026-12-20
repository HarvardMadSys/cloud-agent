"""Claude Code's notice that a background task ended is the one record of that end.

A command run in the background has a ``Bash`` result that only says it
started (``backgroundTaskId``). The ``system``/``task_notification`` Claude
Code writes as the task ends is stored as a ``background_task_ended``
lifecycle event with the task's and the call's ids and how it ended, so the
web app can tell a command still in the background from one that finished.
Shapes from the pinned 2.1.337's stream-json; the statuses are those its
notices carry (``completed``, ``failed``, ``stopped``, ``killed``).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from cloud_agent_host.runtimes import ClaudeCodeRuntime


def _notification(**fields: Any) -> str:
    return json.dumps(
        {
            "type": "system",
            "subtype": "task_notification",
            "task_id": "b8x2k1q9z",
            "tool_use_id": "toolu_01Loop",
            "status": "completed",
            "output_file": "/tmp/claude-11001/-workspace/s1/tasks/b8x2k1q9z.output",
            "summary": 'Background command "for i in 1 2 3; do echo $i; done" completed',
            "session_id": "s1",
            **fields,
        }
    )


@pytest.mark.parametrize("status", ["completed", "failed", "stopped", "killed"])
def test_a_background_tasks_end_is_stored_with_its_ids_and_status(status):
    event = ClaudeCodeRuntime().parse_event(_notification(status=status))

    assert event is not None
    assert event.event_type == "lifecycle"
    # Not the summary, which repeats the command, nor the output file, which
    # the call's own result already names.
    assert event.payload == {
        "phase": "background_task_ended",
        "task_id": "b8x2k1q9z",
        "status": status,
        "tool_use_id": "toolu_01Loop",
    }


def test_every_end_is_stored_not_only_the_first_of_a_run():
    runtime = ClaudeCodeRuntime()
    first = runtime.parse_event(_notification(task_id="b1", tool_use_id="t1"))
    second = runtime.parse_event(_notification(task_id="b2", tool_use_id="t2"))

    assert first is not None and first.payload["task_id"] == "b1"
    assert second is not None and second.payload["task_id"] == "b2"


def test_an_end_without_the_call_id_keeps_the_task_id():
    event = ClaudeCodeRuntime().parse_event(_notification(tool_use_id=None))

    assert event is not None
    assert event.payload == {
        "phase": "background_task_ended",
        "task_id": "b8x2k1q9z",
        "status": "completed",
    }


def test_long_ids_are_cut_to_a_bound():
    event = ClaudeCodeRuntime().parse_event(
        _notification(task_id="b" * 5000, tool_use_id="t" * 5000)
    )

    assert event is not None
    assert len(event.payload["task_id"]) == 128
    assert len(event.payload["tool_use_id"]) == 128


@pytest.mark.parametrize(
    "fields",
    [
        # A Monitor's event: a notice with no end status.
        {"status": None},
        {"status": "running"},
        # A status that is not text is no end status, and is not hashable either.
        {"status": {"state": "completed"}},
        {"status": ["completed"]},
        # A subagent's own notice is its sidechain's.
        {"parent_tool_use_id": "toolu_agent"},
        {"task_id": ""},
        {"task_id": "  "},
        {"task_id": 7},
    ],
    ids=[
        "no-status",
        "running",
        "object-status",
        "list-status",
        "subagent",
        "empty-id",
        "blank-id",
        "numeric-id",
    ],
)
def test_a_notice_that_is_not_an_end_stays_silent(fields):
    runtime = ClaudeCodeRuntime()

    assert runtime.parse_event(_notification(**fields)) is None
    # Silent, and not reported as an unclassified subtype either.
    assert runtime.parse_event(_notification(**fields)) is None
