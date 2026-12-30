"""Codex notifications that a host stored as they came, as the events other runtimes have.

Hosts map commands and MCP calls themselves. Everything else of Codex is stored as a ``raw`` event
with its notification.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_shared.trajectory.facts import is_name

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    type Told = tuple[str, dict[str, Any]]
    type Reading = Callable[[Mapping[str, Any]], Told | None]

#: The name :func:`codex_event` gives the runtime's own bookkeeping.
LOG: Final = "log"
#: The name it gives a text that is told whole each time it changes.
LATEST: Final = "latest"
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
#: The other items that are calls of a tool, which the type of the item names.
_CALLS: Final = frozenset(
    {
        "commandExecution",
        "dynamicToolCall",
        "fileChange",
        "imageGeneration",
        "imageView",
        "mcpToolCall",
        "sleep",
        "webSearch",
    }
)
#: Calls whose start and end a host tells of itself.
_MAPPED: Final = frozenset({"commandExecution", "mcpToolCall"})
_BOOKKEEPING: Final = frozenset(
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


def notification_of(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """The notification in ``payload``. With an id it is a request, which waits for an answer."""
    if payload.get("protocol") != "codex-app-server":
        return None
    value = _mapping(payload.get("notification"))
    return value if is_name(value.get("method")) and value.get("id") is None else None


def words_of(notification: Mapping[str, Any]) -> str | None:
    """What a notification says to the owner, if it says anything in words."""
    message = _mapping(notification.get("params")).get("message")
    return message if isinstance(message, str) else None


def holds_error(payload: Mapping[str, Any]) -> bool:
    """Whether ``payload`` has a notification that reports an error."""
    notification = notification_of(payload)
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


def codex_event(payload: Mapping[str, Any]) -> Told | None:
    """The type and payload of the event that a ``raw`` event's notification stands for.

    None for one that is an event of its own and for a payload without a notification.
    """
    notification = notification_of(payload)
    if notification is None:
        return None
    method, params = notification["method"], _mapping(notification.get("params"))
    stage, item = method.removeprefix("item/"), _mapping(params.get("item"))
    found = None
    if method in _METHODS:
        found = _METHODS[method](params)
    elif stage in ("started", "updated", "completed"):
        call = _call(stage, item, cut=notification.get("lists_cut_by_host") is True)
        found = call or _compaction(stage, item) or _text(stage, item)
    if found is not None:
        owner = {
            name: payload[name]
            for name in ("parent_tool_use_id", "agent_thread_id")
            if name in payload
        }
        return found[0], {**owner, **found[1]}
    # What is told again: the prompt, and calls that a host maps itself.
    again = item.get("type") == "userMessage" or (stage != "completed" and _is_call(item))
    if not holds_error(payload) and (method in _BOOKKEEPING or again):
        # Sorted, because the database keeps the keys of a stored event in an order of its own.
        return LOG, {"text": json.dumps(notification, ensure_ascii=False, sort_keys=True)}
    return None


def _is_call(item: Mapping[str, Any]) -> bool:
    return str(item.get("type")) in _CALLS or item.get("type") == "collabAgentToolCall"


def _call(stage: str, item: Mapping[str, Any], *, cut: bool) -> Told | None:
    """A call of a tool. One that is over tells all of it again, with what came of it.

    ``cut`` says that the host left out part of a list of it, such as the files of a large patch.
    """
    kind, status = item.get("type"), item.get("status")
    name = _COLLABORATION.get(str(item.get("tool"))) if kind == "collabAgentToolCall" else kind
    if not _is_call(item) or kind in _MAPPED or name is None or not is_name(item.get("id")):
        return None
    told = {key: held for key, held in item.items() if key not in ("id", "type", "status")}
    call = {"id": item["id"], "name": name, "input": told, **({"truncated": True} if cut else {})}
    if stage == "started":
        return "tool_use", call
    if stage == "updated":
        return None
    chosen = {}
    if kind == "collabAgentToolCall":
        # The model a new agent has is known only now, and is no part of what the call returned.
        chosen = {key: told[key] for key in ("model", "reasoningEffort") if told.get(key)}
        told = {key: item.get(key) for key in ("receiverThreadIds", "agentsStates")}
    return "tool_use", {
        **chosen,
        **call,
        "output": told,
        "native_tool_status": status or "completed",
        "is_error": bool(item.get("error")) or status in ("declined", "failed"),
    }


def _compaction(stage: str, item: Mapping[str, Any]) -> Told | None:
    phase = {"started": "compaction_start", "completed": "compact_boundary"}.get(stage)
    if item.get("type") != "contextCompaction" or phase is None:
        return None
    return "lifecycle", {"phase": phase, "item": dict(item)}


def _text(stage: str, item: Mapping[str, Any]) -> Told | None:
    """The start of a text or reasoning, or all of it so far. A host tells of its end."""
    kind = {"agentMessage": "message", "reasoning": "thinking"}.get(str(item.get("type")))
    if kind is None or stage == "completed" or not is_name(item.get("id")):
        return None
    text = item.get("text")
    return kind, {
        "native_item_id": item["id"],
        "delta": text if isinstance(text, str) else "",
        "reset": stage == "updated",
        **({"summary": True} if kind == "thinking" else {}),
    }


def _piece(kind: str, *, beside: str = "", summary: bool | None = None) -> Reading:
    def read(params: Mapping[str, Any]) -> Told | None:
        item_id, delta = params.get("itemId"), params.get("delta")
        if not is_name(item_id) or not isinstance(delta, str):
            return None
        return kind, {"native_item_id": f"{item_id}{beside}", "delta": delta, "summary": summary}

    return read


def _output(params: Mapping[str, Any]) -> Told | None:
    delta = params.get("delta")
    if not isinstance(delta, str):
        return None
    return "tool_output", {"tool_use_id": params.get("itemId"), "text": delta}


def _plan(params: Mapping[str, Any]) -> Told | None:
    """A new version of the agent's plan, which other runtimes report as a call of a tool."""
    plan = params.get("plan")
    if not isinstance(plan, list):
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


def _diff(params: Mapping[str, Any]) -> Told | None:
    diff = params.get("diff")
    return (LATEST, {"name": "turn_diff", "text": diff}) if isinstance(diff, str) else None


def _error(params: Mapping[str, Any]) -> Told | None:
    """A failed request, which Codex may send again as other runtimes do."""
    error = _mapping(params.get("error"))
    message = {"message": error.get("message"), "error": error}
    if params.get("willRetry") is True:
        return "lifecycle", {"phase": "api_retry", **message}
    return "error", message


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


_METHODS: Final[dict[str, Reading]] = {
    "error": _error,
    "item/agentMessage/delta": _piece("message"),
    "item/commandExecution/outputDelta": _output,
    "item/reasoning/summaryTextDelta": _piece("thinking", summary=True),
    "item/reasoning/textDelta": _piece("thinking", beside=BESIDE),
    "turn/diff/updated": _diff,
    "turn/plan/updated": _plan,
}
