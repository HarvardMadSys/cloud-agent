"""A Chat model's thinking under Codex, whose items Codex streams and never ends."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from tests.unit.test_live_sessions import _LiveProcess, _protocol_context, _turn_lines

from cloud_agent_host.cli_connection import ResponsesViaChatUrl
from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes import CodexRuntime
from cloud_agent_host.runtimes.live import driver_for


def _note(method: str, *, thread: str | None = "thread-a", **params: object) -> dict:
    owner = {"threadId": thread} if thread else {}
    return {"method": method, "params": {**owner, "turnId": "turn-a", **params}}


def _started(kind: str, item_id: str, **where: str | None) -> dict:
    return _note("item/started", item={"type": kind, "id": item_id}, **where)


def _thought(item_id: str, delta: str, part: int = 0, **where: str | None) -> dict:
    return _note(
        "item/reasoning/summaryTextDelta", itemId=item_id, delta=delta, summaryIndex=part, **where
    )


_END = _note("turn/completed", turn={"id": "turn-a", "status": "completed"})


def _events(tmp_path, *lines: dict, translated: bool = True) -> list:
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    if translated:
        context = replace(context, model_base_url=ResponsesViaChatUrl("https://chat.example/v1"))
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )
    session = driver_for(CodexRuntime()).launch_live(context)
    session.ensure_started(model="gpt", reasoning_effort=None)
    process.feed = _turn_lines({"id": "turn-3", "result": {"turn": {"id": "turn-a"}}})
    turn = session.start_turn(TurnInput(prompt="go", model="gpt"))
    process.feed = _turn_lines(*lines, _END)
    events = list(turn.iter_events())
    assert turn.wait().status == "completed"
    return events


def _thinking(events: list) -> list[tuple[str, str]]:
    return [
        (event.payload["native_item_id"], event.payload["text"])
        for event in events
        if event.event_type == "thinking"
    ]


@pytest.mark.parametrize("thread", ["thread-a", None], ids=["named", "left-out"])
def test_thinking_ends_where_the_next_item_starts(tmp_path, thread):
    command = {"type": "commandExecution", "id": "c1", "command": "ls"}
    events = _events(
        tmp_path,
        _started("reasoning", "r1", thread=thread),
        _thought("r1", "plan ", thread=thread),
        _thought("r1", "it", thread=thread),
        _thought("r1", "check", 1, thread=thread),
        _note("item/started", item=command),
        _note("item/completed", item={**command, "exitCode": 0, "aggregatedOutput": "a"}),
        _started("reasoning", "r2"),
        _thought("r2", "last"),
    )
    assert _thinking(events) == [("r1", "plan it\ncheck"), ("r2", "last")]
    kinds = [event.event_type for event in events]
    assert kinds.index("thinking") < kinds.index("tool_use")
    # As Codex reports any other finished item.
    whole = next(event for event in events if event.event_type == "thinking")
    assert json.loads(whole.raw_line)["method"] == "item/completed"


def _usage(thread: str = "thread-a", *, total: int = 120) -> dict:
    last = {
        "inputTokens": 100,
        "cachedInputTokens": 0,
        "outputTokens": 20,
        "reasoningOutputTokens": 20,
        "totalTokens": 120,
    }
    usage = {"last": last, "total": {**last, "totalTokens": total}}
    return _note("thread/tokenUsage/updated", thread=thread, tokenUsage=usage)


def test_thinking_that_nothing_follows_ends_before_its_calls_usage(tmp_path):
    """The Context view counts what comes after the usage with the next call."""
    events = _events(
        tmp_path,
        _started("reasoning", "r1"),
        _thought("r1", "only this"),
        _usage(),
        _started("reasoning", "r2"),
        _thought("r2", "next call"),
        _usage(total=240),
    )
    assert _thinking(events) == [("r1", "only this"), ("r2", "next call")]
    kinds = [event.event_type for event in events if event.event_type in ("thinking", "usage")]
    assert kinds == ["thinking", "usage", "thinking", "usage"]


def test_another_threads_usage_ends_no_thinking_but_its_own(tmp_path):
    events = _events(
        tmp_path,
        _started("reasoning", "r1"),
        _thought("r1", "still "),
        _usage(thread="thread-b"),
        _thought("r1", "going"),
    )
    assert _thinking(events) == [("r1", "still going")]


def test_a_retried_answer_ends_its_thinking_and_an_empty_one_leaves_none(tmp_path):
    events = _events(
        tmp_path,
        _started("reasoning", "r1"),
        _thought("r1", "cut off"),
        _note("error", error={"message": "Reconnecting... 1/5"}, willRetry=True),
        _started("reasoning", "r2"),
        _started("agentMessage", "m1"),
    )
    assert _thinking(events) == [("r1", "cut off")]


def test_thinking_a_cut_off_turn_left_open_is_not_the_next_ones(tmp_path):
    events = _events(
        tmp_path,
        _started("reasoning", "r1"),
        _thought("r1", "earlier"),
        _note("turn/started", turn={"id": "turn-b"}),
        _started("agentMessage", "m1"),
    )
    assert _thinking(events) == []


def test_a_subagents_thinking_is_kept_apart(tmp_path):
    events = _events(
        tmp_path,
        _started("reasoning", "r1"),
        _started("reasoning", "s1", thread="thread-b"),
        _thought("s1", "theirs", thread="thread-b"),
        _thought("r1", "ours"),
        _started("agentMessage", "m2", thread="thread-b"),
    )
    assert _thinking(events) == [("s1", "theirs"), ("r1", "ours")]
    assert [e.payload.get("agent_thread_id") for e in events if e.event_type == "thinking"] == [
        "thread-b",
        None,
    ]


def test_a_direct_providers_items_are_ended_by_codex_alone(tmp_path):
    events = _events(
        tmp_path,
        _started("reasoning", "r1"),
        _thought("r1", "part"),
        _started("commandExecution", "c1"),
        _note("item/completed", item={"type": "reasoning", "id": "r1", "summary": ["whole"]}),
        translated=False,
    )
    assert _thinking(events) == [("r1", "whole")]
