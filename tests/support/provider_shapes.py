"""How Chat Completions providers differ in the answers that this service already reads.

Each is an answer's payloads: a tool call named ``tool`` with ``arguments``, or a text.
"""

from __future__ import annotations

import json
from typing import Any

ARGUMENTS = json.dumps({"command": "echo one"})
_USAGE = {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12}
_TOTALS: dict[str, Any] = {"choices": [], "usage": _USAGE}


def _part(delta: dict[str, Any], finish: str | None = None, index: int | None = 0) -> dict:
    return {"choices": [{"index": index, "delta": delta, "finish_reason": finish}]}


def _call(index: int, call: str | None, name: str | None, arguments: str | None) -> dict:
    function = {"name": name, "arguments": arguments}
    named = {key: value for key, value in function.items() if value is not None}
    entry: dict[str, Any] = {"index": index, "type": "function", "function": named}
    return entry if call is None else {**entry, "id": call}


def provider_shapes(tool: str) -> dict[str, list[dict[str, Any]]]:
    """The answers by what is odd about them."""

    def calls(*entries: dict, **more: Any) -> dict:
        return _part({"role": "assistant", "tool_calls": list(entries), **more})

    whole = calls(_call(0, "c1", tool, ARGUMENTS))
    done = _part({}, "tool_calls")
    head, tail = ARGUMENTS[:9], ARGUMENTS[9:]
    return {
        "an empty id": [
            calls(_call(0, "", tool, ARGUMENTS)),
            _part({"tool_calls": [_call(1, "", tool, ARGUMENTS)]}),
            done,
            _TOTALS,
        ],
        "no id": [calls(_call(0, None, tool, ARGUMENTS)), done, _TOTALS],
        "two without an id": [
            calls(_call(0, None, tool, ARGUMENTS), _call(1, None, tool, ARGUMENTS)),
            done,
            _TOTALS,
        ],
        "an empty finish reason": [
            _part({"role": "assistant", "content": ""}, ""),
            _part({"tool_calls": [_call(0, "c1", tool, ARGUMENTS)]}, ""),
            done,
            _TOTALS,
        ],
        "no choice index": [
            _part({"tool_calls": [_call(0, "c1", tool, ARGUMENTS)]}, index=None),
            _part({}, "tool_calls", index=None),
            _TOTALS,
        ],
        "the name again": [
            calls(_call(0, "c1", tool, head)),
            _part({"tool_calls": [_call(0, "c1", tool, tail)]}),
            done,
            _TOTALS,
        ],
        "an empty name later": [
            calls(_call(0, "c1", tool, head)),
            _part({"tool_calls": [_call(0, "", "", tail)]}),
            done,
            _TOTALS,
        ],
        "stop after a call": [whole, _part({}, "stop"), _TOTALS],
        "the same id each time": [calls(_call(0, "call_0", tool, ARGUMENTS)), done, _TOTALS],
        "half a character": [
            _part({"role": "assistant", "content": "smile \ud83d"}),
            _part({"content": "\ude42 done"}),
            _part({}, "stop"),
            _TOTALS,
        ],
        "half a character in arguments": [
            calls(_call(0, "c1", tool, ARGUMENTS[:-2] + "\ud83d")),
            _part({"tool_calls": [_call(0, None, None, '\ude42"}')]}),
            done,
            _TOTALS,
        ],
        "reasoning details": [
            _part({"reasoning": "hm", "reasoning_details": [{"type": "reasoning.text"}]}),
            _part({"content": "ok", "tool_calls": [_call(0, "c1", tool, ARGUMENTS)]}),
            done,
            _TOTALS,
        ],
        "usage at the end": [whole, {**done, "usage": _USAGE}],
        "empty usage before": [{**whole, "usage": None}, {**done, "usage": None}, _TOTALS],
    }
