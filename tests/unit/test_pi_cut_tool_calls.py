"""pi runs no tool call that the model's answer ended in: the bridge's rules, run in Node.

``tests/external/test_pi_cut_tool_calls_cli.py`` checks the same with the real CLI.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_BRIDGE = Path(__file__).resolve().parents[2] / "deploy/sandbox/pi-mcp-bridge.ts"
_RUN = ["node", "--no-warnings", "--experimental-transform-types", "--input-type=module"]
#: Loads the bridge beside a stand-in for pi, sends it events, and prints what it answers.
_HARNESS = """
const { default: bridge } = await import(process.argv[1]);
const handlers = {};
await bridge({
  on: (name, handler) => (handlers[name] ??= []).push(handler),
  registerCommand: () => {},
  registerTool: () => {},
});
const answers = [];
for (const event of JSON.parse(process.argv[2])) {
  for (const handler of handlers[event.type] ?? []) {
    const answer = await handler(event, {});
    if (answer) answers.push([event.toolCallId, answer]);
  }
}
console.log(JSON.stringify(answers));
"""


def _node_reads_typescript() -> bool:
    if shutil.which("node") is None:
        return False
    return subprocess.run([*_RUN, "-e", ""], capture_output=True, timeout=30).returncode == 0


pytestmark = pytest.mark.skipif(
    not _node_reads_typescript(), reason="needs a Node.js that reads TypeScript"
)


def _answers(events: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """What the bridge answered to ``events``, each with the id of its call."""
    ran = subprocess.run(
        [*_RUN, "-e", _HARNESS, _BRIDGE.as_uri(), json.dumps(events)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return [(call, answer) for call, answer in json.loads(ran.stdout)]


def _refused(events: list[dict[str, Any]]) -> list[str]:
    return [call for call, answer in _answers(events) if answer.get("block") is True]


def _answer(
    *calls: tuple[str, list[str], dict[str, Any]],
    stop: str = "toolUse",
    tokens: int = 110,
    without: str | None = None,
) -> list[dict[str, Any]]:
    """The events of an answer with ``calls``: their id, the pieces of their arguments, and
    what pi made of them. ``without`` leaves out one kind of event."""
    content = [
        {"type": "toolCall", "id": call, "name": "t", "arguments": a} for call, _, a in calls
    ]
    whole = {
        "role": "assistant",
        "content": content,
        "stopReason": stop,
        "usage": {"totalTokens": tokens},
    }
    events: list[dict[str, Any]] = [{"type": "message_start", "message": {**whole, "content": []}}]
    for place, (_, pieces, _) in enumerate(calls):
        changes = [{"type": "toolcall_start"}]
        changes += [{"type": "toolcall_delta", "delta": piece} for piece in pieces]
        changes += [{"type": "toolcall_end", "toolCall": content[place]}]
        events += [
            {"type": "message_update", "assistantMessageEvent": {**change, "contentIndex": place}}
            for change in changes
        ]
    events.append({"type": "message_end", "message": whole})
    events += [{"type": "tool_call", "toolCallId": call, "input": a} for call, _, a in calls]
    if without is None:
        return events
    return [
        event
        for event in events
        if without not in (event["type"], event.get("assistantMessageEvent", {}).get("type"))
    ]


def test_a_call_the_answer_ended_in_is_refused():
    run = []
    for pieces, stop, tokens in [
        (['{"command": "rm -rf bu'], "stop", 0),
        # Some providers name a cut call a finished one.
        (['{"command": "rm -rf bu'], "toolUse", 110),
        (['{"command": "echo \\'], "stop", 110),
        (['{"edits": [{"old": "}"}'], "stop", 110),
        # The limit can fall right behind the object.
        (['{"command":', ' "ls"}'], "length", 110),
        # The answer ended before the first character of the arguments.
        ([], "length", 110),
        ([], "stop", 0),
        (["", " "], "stop", 0),
    ]:
        answers = _answers(_answer(("a", pieces, {"command": "x"}), stop=stop, tokens=tokens))
        if [(call, answer["block"]) for call, answer in answers] != [("a", True)] or (
            "not run" not in answers[0][1]["reason"]
        ):
            run.append((pieces, stop, tokens, answers))
    assert not run


def test_a_whole_call_runs():
    refused = []
    for pieces, stop, tokens in [
        (['{"command": "echo ', '\\"}{[\\\\"}'], "toolUse", 110),
        # Some providers end an answer with calls with `stop`, or count no tokens.
        (['{"command": "ls"}'], "stop", 0),
        ([], "toolUse", 0),
        ([], "stop", 110),
    ]:
        if answers := _answers(_answer(("a", pieces, {}), stop=stop, tokens=tokens)):
            refused.append((pieces, stop, tokens, answers))
    assert not refused


def test_only_the_cut_call_of_an_answer_is_refused():
    calls = [("a", ['{"x": 1}'], {"x": 1}), ("b", ['{"x": 1'], {"x": 1})]

    assert _refused(_answer(*calls, stop="stop", tokens=0)) == ["b"]


def test_an_id_that_a_later_answer_uses_again_is_judged_anew():
    cut = _answer(("call_0", ['{"x": 1'], {"x": 1}))
    whole = _answer(("call_0", ['{"x": 1}'], {"x": 1}))

    assert len(_refused(cut + whole)) == 1
    assert len(_refused(whole + cut)) == 1


def test_two_calls_of_one_answer_with_the_same_id_run_only_if_both_are_whole():
    calls = [("same", ['{"x": 1'], {"x": 1}), ("same", ['{"x": 1}'], {"x": 1})]

    assert _refused(_answer(*calls)) == ["same", "same"]


def test_a_call_whose_events_are_missing_is_refused():
    refused = {
        event: _refused(_answer(("a", ['{"x": 1}'], {"x": 1}), without=event))
        for event in ["message_update", "toolcall_end", "message_end"]
    }
    assert refused == {key: ["a"] for key in refused}


def test_a_call_made_by_a_tool_itself_runs():
    nested = {"type": "tool_call", "toolCallId": "n", "parentToolCallId": "a", "input": {}}

    assert _refused([*_answer(("a", ["{}"], {})), nested]) == []


@pytest.mark.parametrize("failed", [True, False])
def test_a_failed_mcp_call_is_marked_as_failed(failed):
    result = {"type": "tool_result", "toolCallId": "a", "isError": False}
    details = {"server": "session", "tool": "t", "unsupported": [], "failed": failed}

    marked = [("a", {"isError": True})] if failed else []
    assert _answers([{**result, "details": details}]) == marked
    assert _answers([result]) == []
