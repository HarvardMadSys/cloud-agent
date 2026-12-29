"""Codex notifications that a host stored as they came, as the events other runtimes have.

Hosts map commands and MCP calls themselves. Everything else of Codex is stored as a ``raw`` event
with its notification.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_shared.trajectory.facts import is_name

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The name :func:`codex_event` gives the runtime's own bookkeeping.
LOG: Final = "log"
#: What follows the id of a reasoning item in the id of its full text, which Codex may tell beside
#: the summary under one id. Its end is told once, for both.
BESIDE: Final = ":reasoning"

#: The calls by which an agent works with others, and the names the model knows them by.
_COLLABORATION: Final = {
    "spawnAgent": "spawn_agent",
    "sendInput": "send_input",
    "resumeAgent": "resume_agent",
    "wait": "wait",
    "closeAgent": "close_agent",
    "sendMessage": "send_message",
    "followupTask": "followup_task",
    "interruptAgent": "interrupt_agent",
    "listAgents": "list_agents",
}
_PROGRESS: Final = frozenset(
    {
        "thread/started",
        "thread/status/changed",
        "thread/tokenUsage/updated",
        "turn/started",
        "remoteControl/status/changed",
        "account/rateLimits/updated",
        "item/reasoning/summaryPartAdded",
        "item/mcpToolCall/progress",
    }
)
_STEP_STATES: Final = {
    "pending": "pending",
    "inProgress": "in_progress",
    "completed": "completed",
}
#: The method of a piece of text, and what the text is.
_PIECES: Final = {
    "item/agentMessage/delta": "message",
    "item/reasoning/summaryTextDelta": "thinking",
    "item/reasoning/textDelta": "thinking",
}


def codex_event(payload: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The type and payload of the event that a ``raw`` event's notification stands for.

    None for one that is an event of its own, as is anything that reports an error, and for a
    payload without a notification.
    """
    notification = _notification(payload)
    if notification is None or holds_error(payload):
        return None
    method, params = notification["method"], _mapping(notification.get("params"))
    item = _mapping(params.get("item"))
    owner = {
        name: payload[name] for name in ("parent_tool_use_id", "agent_thread_id") if name in payload
    }
    found = (
        _plan(method, params)
        or _collaboration(method, item)
        or _text(method, params, item)
        or _output(method, params)
    )
    if found is not None:
        return found[0], {**owner, **found[1]}
    if method in _PROGRESS or _repeats(method, item):
        return LOG, {"text": json.dumps(notification, ensure_ascii=False)}
    return None


def holds_error(payload: Mapping[str, Any]) -> bool:
    """Whether ``payload`` is a notification that reports an error."""
    notification = _notification(payload)
    if notification is None:
        return False
    params = _mapping(notification.get("params"))
    item = _mapping(params.get("item"))
    status = (
        _mapping(params.get("status")).get("type") or params.get("status") or item.get("status")
    )
    return bool(
        notification["method"] == "error"
        or notification.get("error")
        or params.get("error")
        or item.get("error")
        or params.get("is_error") is True
        or status in ("failed", "error")
    )


def _notification(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    if payload.get("protocol") != "codex-app-server":
        return None
    value = _mapping(payload.get("notification"))
    # With an id it is a request, which waits for an answer.
    return value if is_name(value.get("method")) and value.get("id") is None else None


def _plan(method: str, params: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """A new version of the agent's plan, which other runtimes report as a call of a tool."""
    plan = params.get("plan")
    if method != "turn/plan/updated" or not isinstance(plan, list):
        return None
    steps = [
        {"step": step.get("step"), "status": _STEP_STATES.get(str(step.get("status")))}
        for step in map(_mapping, plan)
    ]
    if not all(isinstance(step["step"], str) and step["status"] for step in steps):
        return None
    return "tool_use", {
        "name": "update_plan",
        "input": {"explanation": params.get("explanation"), "plan": steps},
        "native_tool_status": "completed",
    }


def _collaboration(method: str, item: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    name = _COLLABORATION.get(str(item.get("tool")))
    if item.get("type") != "collabAgentToolCall" or name is None or not is_name(item.get("id")):
        return None
    if method in ("item/started", "item/updated"):
        return "tool_use", {"id": item["id"], "name": name, "input": dict(item)}
    if method != "item/completed":
        return None
    outcome = {name: item.get(name) for name in ("status", "receiverThreadIds", "agentsStates")}
    return "tool_result", {
        "tool_use_id": item["id"],
        "content": json.dumps(outcome, ensure_ascii=False),
        "item": dict(item),
        **({"native_tool_status": "cancelled"} if item.get("status") == "interrupted" else {}),
    }


def _text(
    method: str, params: Mapping[str, Any], item: Mapping[str, Any]
) -> tuple[str, dict[str, Any]] | None:
    """A piece of a text, or the whole of it so far."""
    if method in _PIECES and is_name(params.get("itemId")) and isinstance(params.get("delta"), str):
        whole = method == "item/reasoning/textDelta"
        return _PIECES[method], {
            "native_item_id": f"{params['itemId']}{BESIDE}" if whole else params["itemId"],
            "delta": params["delta"],
            "reset": False,
            **({"summary": True} if method == "item/reasoning/summaryTextDelta" else {}),
        }
    kind = {"agentMessage": "message", "reasoning": "thinking"}.get(str(item.get("type")))
    if (
        kind is None
        or method not in ("item/started", "item/updated")
        or not is_name(item.get("id"))
    ):
        return None
    text = item.get("text")
    return kind, {
        "native_item_id": item["id"],
        "delta": text if isinstance(text, str) else "",
        "reset": method == "item/updated",
        **({"summary": True} if kind == "thinking" else {}),
    }


def _output(method: str, params: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    if method != "item/commandExecution/outputDelta" or not isinstance(params.get("delta"), str):
        return None
    return "tool_output", {"tool_use_id": params.get("itemId"), "text": params["delta"]}


def _repeats(method: str, item: Mapping[str, Any]) -> bool:
    """Whether an item is told of again that has events of its own, or repeats the prompt."""
    told = {"item/started", "item/updated"}
    if item.get("type") == "userMessage":
        return method in told | {"item/completed"}
    return method in told and item.get("type") in ("commandExecution", "mcpToolCall")


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}
