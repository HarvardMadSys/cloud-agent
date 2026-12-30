"""What each runtime reports, as the model requests and compactions that the Context view counts."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.support.usage import reported_requests, reported_spans

from cloud_agent.domain.execution import ReportedEvent

Told = tuple[str, dict[str, Any]]


def _claude(
    kind: str, answer: str, fresh: int, read: int, written: int, output: int, **said: Any
) -> Told:
    """A part of an answer of Claude Code, each of which repeats the counts of the request."""
    usage = {
        "input_tokens": fresh,
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": written,
        "output_tokens": output,
    }
    named: dict[str, Any] = {"tool_use": {"id": "t", "name": "Bash", "input": {}}, "usage": {}}
    return kind, {"usage": usage, "usage_id": answer, **named.get(kind, {"text": "Hm"}), **said}


_RETURNED: Told = ("tool_result", {"tool_use_id": "t", "content": "a.txt"})
_RESULT: Told = (
    "lifecycle",
    {"phase": "result", "usage_scope": "attempt", "usage": {"input_tokens": 9_999}},
)


def _codex(total: int, size: int, output: int = 30, thread: str = "main", **said: Any) -> Told:
    """A call of Codex that the host counted, named by all its thread had used by then."""
    counts = {"input_tokens": size, "cache_read_tokens": 0, "output_tokens": output}
    return "usage", {**counts, "usage_id": f"codex:{thread}:{total}", **said}


def _notified(method: str, **params: Any) -> Told:
    return "raw", {
        "protocol": "codex-app-server",
        "text": method,
        "notification": {"method": method, "params": params},
    }


def _said(name: str) -> list[Told]:
    item = {"type": "agentMessage", "id": name}
    return [
        _notified("item/started", item=item | {"text": ""}),
        _notified("item/completed", item=item | {"text": "Hm"}),
    ]


_SHORTENING = {"type": "contextCompaction", "id": "c1"}


def _bridge(kind: str, **properties: Any) -> Told:
    event = {"type": kind, "properties": properties}
    return "raw", {"text": json.dumps({"bridge": "event", "turn_id": "x", "event": event})}


def _step(name: str, fresh: int, read: int, written: int) -> Told:
    tokens = {
        "input": fresh,
        "output": 40,
        "reasoning": 10,
        "cache": {"read": read, "write": written},
    }
    part = {"id": name, "type": "step-finish", "reason": "stop", "tokens": tokens}
    return _bridge("message.part.updated", part=part)


@pytest.mark.parametrize(
    ("runtime", "events", "sizes", "compactions"),
    [
        pytest.param(
            "claude-code",
            [
                _claude("thinking", "m1", 10, 1_000, 200, 1),
                _claude("tool_use", "m1", 10, 1_000, 200, 30),
                _RETURNED,
                _claude("message", "m2", 5, 1_300, 50, 12),
                _RESULT,
            ],
            [1_210, 1_355],
            0,
            id="Claude Code repeats the counts in every part and sums them at the end",
        ),
        pytest.param(
            "claude-code",
            [
                _claude("thinking", "m1", 0, 0, 0, 0),
                _claude("tool_use", "m1", 0, 0, 0, 0),
                _claude("usage", "m1", 100, 48_000, 0, 30),
                _RETURNED,
                _claude("message", "m2", 0, 0, 0, 0),
                # Answered wholly from the cache: it has a size all the same.
                _claude("usage", "m2", 0, 48_900, 0, 9),
            ],
            [48_100, 48_900],
            0,
            id="our chat translator knows a size only as the answer ends",
        ),
        pytest.param(
            "claude-code",
            [
                _claude("message", "m1", 10, 1_000, 200, 1),
                ("lifecycle", {"phase": "compact_boundary", "compaction": {"trigger": "auto"}}),
                _claude("message", "m2", 0, 0, 0, 7),
                ("lifecycle", {"phase": "result"}),
            ],
            [1_210, None],
            1,
            id="a provider that never says how large a request was",
        ),
        pytest.param(
            "claude-code",
            [
                _claude("message", "m1", 10, 1_000, 200, 1),
                _claude("thinking", "m2", 0, 0, 0, 0),
            ],
            [1_210],
            0,
            id="an answer that is still being written may yet tell its size",
        ),
        pytest.param(
            "codex",
            [
                *_said("a"),
                _codex(1_500, 1_200),
                _codex(1_500, 1_200),
                *_said("b"),
                _codex(3_200, 1_500),
                # What Codex estimates after a compaction, as the host once stored it.
                _codex(3_200, 0, 0),
            ],
            [1_200, 1_500],
            0,
            id="Codex tells of a call again",
        ),
        pytest.param(
            "codex",
            [
                *_said("a"),
                _codex(1_500, 1_200),
                *_said("b"),
                _codex(1_500, 0, 0, context_window=272_000),
                *_said("c"),
                ("lifecycle", {"phase": "result"}),
            ],
            [1_200, None, None],
            0,
            id="Codex on a provider that leaves out the counts",
        ),
        pytest.param(
            "codex",
            [
                *_said("a"),
                _codex(1_500, 1_200),
                _notified("item/started", item=_SHORTENING),
                _notified("thread/compacted", turnId="t1"),
                _notified("item/completed", item=_SHORTENING),
            ],
            [1_200],
            1,
            id="Codex tells of one compaction in three ways",
        ),
        pytest.param(
            "pi",
            [
                (
                    "usage",
                    {"input_tokens": 100, "cache_read_tokens": 4_000, "cache_write_tokens": 50},
                ),
                ("lifecycle", {"phase": "compact_boundary", "completed": True, "compaction": {}}),
                ("lifecycle", {"phase": "compaction_aborted", "completed": False}),
            ],
            [4_150],
            1,
            id="pi tells of a compaction that it gave up",
        ),
        pytest.param(
            "opencode",
            [
                _step("p1", 300, 9_000, 100),
                _step("p1", 300, 9_000, 100),
                _bridge("message.part.updated", part={"type": "compaction", "auto": True}),
                _bridge("session.compacted", sessionID="s"),
                # A line that was cut to size.
                ("raw", {"text": '{"bridge":"event","event":{"type":"message.part.upda'}),
            ],
            [9_400],
            1,
            id="OpenCode tells of a step again and of a compaction twice",
        ),
    ],
)
def test_a_request_counts_once_with_the_size_that_its_cli_reported(
    runtime: str, events: list[Told], sizes: list[int | None], compactions: int
) -> None:
    told = [ReportedEvent(*event) for event in events]
    assert reported_requests(runtime, told) == sizes
    names = [
        span.name
        for span in reported_spans(runtime, told).values()
        if span.kind == "event" and span.state == "done"
    ]
    assert len({"compaction_start", "compact_boundary"}.intersection(names)) == compactions
    assert names.count("compaction_start") + names.count("compact_boundary") == compactions


@pytest.mark.parametrize(
    ("runtime", "events"),
    [
        (
            "claude-code",
            [
                _claude("tool_use", "a", 10, 0, 0, 1, name="Task"),
                _claude("message", "b", 50_000, 0, 0, 1, parent_tool_use_id="t"),
                _claude("message", "c", 0, 0, 0, 0, parent_tool_use_id="t"),
                _RETURNED,
                _claude("message", "d", 20, 0, 0, 1),
                ("lifecycle", {"phase": "result"}),
            ],
        ),
        (
            "codex",
            [
                *_said("a"),
                _codex(40, 10),
                _codex(50_030, 50_000, thread="sub", agent_thread_id="sub"),
                _codex(50_030, 0, 0, thread="sub", agent_thread_id="sub", context_window=1),
                *_said("b"),
                _codex(90, 20),
            ],
        ),
    ],
)
def test_a_subagents_requests_are_not_the_conversations(runtime: str, events: list[Told]) -> None:
    told = [ReportedEvent(*event) for event in events]
    assert reported_requests(runtime, told) == [10, 20]
    assert reported_requests(runtime, told, of_subagents=True)[0] == 50_000
