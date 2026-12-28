"""An event whose fields hold unexpected JSON is passed over: the thread's profile is still built.

Every field the reducer reads is replaced, one at a time, with every kind of JSON value.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent.context.context_profile import ContextProfileAccumulator
from cloud_agent.context.context_view import assemble_thread_context

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

T0 = datetime(2026, 10, 1, tzinfo=UTC)
USAGE = {
    "input_tokens": 5,
    "cache_read_input_tokens": 3,
    "cache_creation_input_tokens": 2,
    "output_tokens": 4,
}
COUNTS = {"chars": 9, "ascii": 9, "cjk": 0}
CLAUDE = {**COUNTS, "usage": USAGE, "usage_id": "u1", "usage_scope": "message", "block_ms": 5}


def _codex(method: str, **params: Any) -> dict[str, Any]:
    return {"notification": {"method": method, "params": {"turnId": "T", **params}}}


def _opencode(kind: str, **properties: Any) -> dict[str, Any]:
    return {"raw_text": {"event": {"type": kind, "properties": properties}}}


#: One event of each kind, as the reducer is given them. ``raw_text`` is stored as JSON text.
EVENTS: list[tuple[str, dict[str, Any]]] = [
    ("message", CLAUDE),
    ("thinking", {**CLAUDE, "usage_id": "u2", "truncated": True}),
    ("message", {**CLAUDE, "parent_tool_use_id": "p", "agent_thread_id": "a"}),
    ("user_message", COUNTS),
    ("tool_use", {**COUNTS, "tool_name": "EnterPlanMode", "tool_id": "t1"}),
    ("tool_use", {**COUNTS, "tool_name": "Skill", "tool_id": "t2"}),
    ("tool_result", {**COUNTS, "tool_id": "t2"}),
    (
        "lifecycle",
        {
            "phase": "started",
            "context_injections": [{"producer": "skills", "items": 2, "names": ["a"], **COUNTS}],
        },
    ),
    (
        "lifecycle",
        {
            "phase": "context_injection",
            "injection": {"source": "s", "label": "l", "chars": 4},
            "text_chars": 4,
            "ascii": 4,
        },
    ),
    (
        "lifecycle",
        {
            "phase": "context_prune",
            "prune": {"source": "s", "tool": "t", "call_id": "c", "chars": 3},
        },
    ),
    (
        "lifecycle",
        {
            "phase": "init",
            "model": "m",
            "permission_mode": "plan",
            "snapshot": {"source": "claude_init", "status": "ok"},
        },
    ),
    (
        "lifecycle",
        {
            "phase": "context_snapshot",
            "snapshot": {
                "source": "claude",
                "status": "ok",
                "total_tokens": 5,
                "context_window": 100,
            },
        },
    ),
    (
        "lifecycle",
        {
            "phase": "request_prefix",
            "prefix": {
                "fp": "f1",
                "protocol": "anthropic",
                "mode": "m",
                "model": "m",
                "system": {**COUNTS, "parts": 1},
                "tools": {**COUNTS, "count": 1},
            },
        },
    ),
    (
        "lifecycle",
        {
            "phase": "compact_boundary",
            "completed": True,
            "compaction": {"trigger": "auto", "pre_tokens": 9, "post_tokens": 3},
            "text_chars": 1,
        },
    ),
    ("lifecycle", {"phase": "compaction_summary", "text_chars": 3, "ascii": 3}),
    ("lifecycle", {"phase": "result", "context_windows": {"m": 200_000}}),
    (
        "usage",
        {
            "input_tokens": 5,
            "output_tokens": 3,
            "cache_read_tokens": 1,
            "cache_write_tokens": 1,
            "model": "m",
            "context_window": 9,
            "usage_id": "codex:t:5",
        },
    ),
    ("raw", _codex("turn/started", turn={"id": "T"})),
    (
        "raw",
        _codex(
            "thread/tokenUsage/updated",
            tokenUsage={
                "last": {
                    "inputTokens": 5,
                    "cachedInputTokens": 1,
                    "outputTokens": 2,
                    "totalTokens": 7,
                },
                "total": {"totalTokens": 7},
                "modelContextWindow": 100,
            },
        ),
    ),
    ("raw", _codex("thread/compacted")),
    ("raw", _codex("item/completed", item={"id": "i", "type": "contextCompaction"})),
    ("raw", _opencode("message.part.updated", part={"type": "compaction", "auto": True})),
    ("raw", _opencode("session.compacted")),
    (
        "raw",
        _opencode(
            "message.part.updated",
            part={
                "type": "step-finish",
                "id": "p1",
                "tokens": {"input": 5, "output": 2, "cache": {"read": 1, "write": 1}},
            },
        ),
    ),
]
ODD: tuple[Any, ...] = (
    *(None, True, False, 0, -1, 1.5, 2**70, float("inf"), float("nan")),
    *("", "x", [], [1], ["a", {}], {}, {"a": [1]}),
)


def _paths(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    """The place of every value inside ``value``, at any depth."""
    inside: Iterable[tuple[Any, Any]] = ()
    if isinstance(value, dict):
        inside = value.items()
    elif isinstance(value, list):
        inside = enumerate(value)
    for key, inner in inside:
        yield (*path, key)
        yield from _paths(inner, (*path, key))


def _with(payload: dict[str, Any], path: tuple[Any, ...], value: Any) -> dict[str, Any]:
    changed = copy.deepcopy(payload)
    at: Any = changed
    for key in path[:-1]:
        at = at[key]
    at[path[-1]] = value
    return changed


def _view(events: list[tuple[str, dict[str, Any]]]) -> None:
    """Build the profile of ``events`` as it is stored, and the thread's view of it."""
    accumulator = ContextProfileAccumulator(attempt_id=1, job_id="j1")
    accumulator.extend(
        {
            "id": seq,
            "seq": seq,
            "event_type": kind,
            "created_at": T0,
            "payload": {
                key: json.dumps(value) if key == "raw_text" else value
                for key, value in payload.items()
            },
        }
        for seq, (kind, payload) in enumerate(events, start=1)
    )
    profile = json.loads(json.dumps(accumulator.finish(), allow_nan=False))
    view = assemble_thread_context(
        thread_id="th",
        generated_at=T0,
        jobs=[{"job_id": "j1", "turn_no": 1, "created_at": T0, "runtime": "claude-code"}],
        attempts=[{"attempt_id": 1, "job_id": "j1", "profile": profile}],
    )
    view.model_dump_json()


@pytest.mark.parametrize("index", range(len(EVENTS)))
def test_a_field_with_unexpected_json_leaves_the_thread_readable(index: int):
    kind, payload = EVENTS[index]
    failed = []
    for path in _paths(payload):
        for odd in ODD:
            changed = (kind, _with(payload, path, odd))
            try:
                _view([*EVENTS[:index], changed, *EVENTS[index + 1 :]])
            except Exception as exc:  # every shape that fails, in one report
                failed.append(f"{path} = {odd!r}: {exc!r}")
    assert not failed, "\n".join(failed)
