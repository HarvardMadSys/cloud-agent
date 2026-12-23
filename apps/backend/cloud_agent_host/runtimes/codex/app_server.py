"""Pure readings of the Codex app-server's notifications (0.145.0, 0.174.0)."""

from __future__ import annotations

import json
from typing import Any

from cloud_agent_shared.event_payloads import codex_usage_is_estimate


def codex_error_text(message: str) -> str:
    """Codex's error message without the address and request ids it appends to HTTP errors."""
    return message.split(", url: ", 1)[0]


def codex_tool_output(item: dict[str, Any]) -> str:
    """What a command or an MCP call returned, as the text the owner reads.

    An MCP call's ``result`` is an object, stored as JSON; its ``error`` names a message.
    """
    output = item.get("aggregatedOutput") or item.get("result")
    if not output:
        error = item.get("error")
        output = (error.get("message") or error) if isinstance(error, dict) else error
    if output is None or isinstance(output, str):
        return output or ""
    return json.dumps(output, ensure_ascii=False, default=str)


def _count(value: Any) -> bool:
    """Whether a protocol counter is a token count: a non-negative integer."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _turn_usage(
    params: dict[str, Any], *, active_turn: str | None, thread_turn: str | None
) -> dict[str, Any] | None:
    """One model call's usage event payload, if this notification is the active turn's.

    ``tokenUsage.last`` is the thread's latest model call and ``total`` its running sum.
    Codex repeats a notification without a new call (a rate-limit refresh); a repeat
    names the same total, so the identity made of the thread and its total counts a call
    once. ``reasoningOutputTokens`` is part of ``outputTokens``, and ``inputTokens``
    already includes cached input. The context window is left out unless Codex names one.
    Codex's own estimate is no call: it stays raw, with the total that tells it from a call
    without counts.
    """
    thread_id = params.get("threadId")
    usage = params.get("tokenUsage")
    if not isinstance(thread_id, str) or not thread_id or not isinstance(usage, dict):
        return None
    if not active_turn or thread_turn != active_turn:
        return None
    last, total = usage.get("last"), usage.get("total")
    if not isinstance(last, dict) or not isinstance(total, dict):
        return None
    if codex_usage_is_estimate(usage):
        return None
    counters = {
        "input_tokens": last.get("inputTokens"),
        "output_tokens": last.get("outputTokens"),
        "cache_read_tokens": last.get("cachedInputTokens"),
        "cache_write_tokens": last.get("cacheWriteInputTokens", 0),
        "reasoning_output_tokens": last.get("reasoningOutputTokens"),
    }
    thread_total = total.get("totalTokens")
    if not all(_count(value) for value in (*counters.values(), thread_total)):
        return None
    window = usage.get("modelContextWindow")
    return {
        **counters,
        **({"context_window": window} if window and _count(window) else {}),
        "usage_id": f"codex:{thread_id}:{thread_total}",
        "text": f"{counters['input_tokens']} in / {counters['output_tokens']} out tokens",
    }


class CodexTurnUsage:
    """Which turn each subagent thread was spawned in, kept for the process.

    A subagent's model calls count only while the turn that spawned it is running.
    """

    def __init__(self) -> None:
        """Start knowing of no subagent."""
        self._spawned_in: dict[str, str] = {}

    def spawned(self, thread_id: str, turn_id: str | None) -> None:
        """Record that ``thread_id`` was spawned in ``turn_id`` (the first time seen)."""
        if turn_id:
            self._spawned_in.setdefault(thread_id, turn_id)

    def counted(
        self, params: dict[str, Any], active_turn: str | None, owner: dict[str, str]
    ) -> dict[str, Any] | None:
        """A usage event's payload, marked as ``owner``'s, or ``None`` if it counts nowhere."""
        thread_turn = (
            self._spawned_in.get(str(params.get("threadId"))) if owner else params.get("turnId")
        )
        usage = _turn_usage(params, active_turn=active_turn, thread_turn=thread_turn)
        return {**usage, **owner} if usage else None
