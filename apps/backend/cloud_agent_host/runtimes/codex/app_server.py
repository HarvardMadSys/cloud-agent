"""Pure readings of the Codex app-server's notifications (0.145.0, 0.174.0)."""

from __future__ import annotations

from typing import Any

from cloud_agent_host.runtimes.events import _payload_text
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
    return _payload_text(output)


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
    once in its turn. ``reasoningOutputTokens`` is part of ``outputTokens``, and ``inputTokens``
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


#: The counts of a ``TokenUsageBreakdown`` that a model call can raise.
_CALL_COUNTS = (
    "inputTokens",
    "cachedInputTokens",
    "cacheWriteInputTokens",
    "outputTokens",
    "reasoningOutputTokens",
)


class CodexTurnUsage:
    """What tells one turn's model calls from another's, kept for the process.

    A subagent's model calls count only while the turn that spawned it is running. A report
    Codex repeats in a later turn is the earlier turn's call.
    """

    def __init__(self) -> None:
        """Start knowing of no subagent and of no call."""
        self._spawned_in: dict[str, str] = {}
        #: The thread an earlier process ran, whose total so far is not known.
        self._resumed_thread: str | None = None
        #: Each thread's latest total, and the turn that first reported it.
        self._latest: dict[str, tuple[Any, dict[str, Any]]] = {}
        #: The turn in which the resumed thread is compacting.
        self._compacting_in: Any = None

    def resumed(self, thread_id: str) -> None:
        """Record that ``thread_id`` made calls before this process."""
        self._resumed_thread = thread_id

    def compacting(self, params: dict[str, Any], *, ended: bool) -> None:
        """Record that the resumed thread started a compaction, or ended it."""
        if params.get("threadId") == self._resumed_thread:
            self._compacting_in = None if ended else params.get("turnId")

    def restated(self, params: dict[str, Any]) -> bool:
        """Whether this report repeats a call of an earlier turn; asked once for each report.

        Codex reports the latest call again when the provider answers a compaction's request,
        so a turn that starts with a compaction starts with the turn before's last call. A
        call always raises some count of the total, unless its endpoint reported none: that
        one has no count in ``last`` either, and is no repeat.

        Codex does not say what a resumed thread's total was. A report that arrives first,
        and during a compaction, is a repeat: the compaction's own call is reported after it,
        or not at all when the provider compacts.
        """
        thread_id, turn_id = params.get("threadId"), params.get("turnId")
        usage = params.get("tokenUsage")
        if not isinstance(thread_id, str) or not isinstance(usage, dict):
            return False
        last, total = usage.get("last"), usage.get("total")
        if not isinstance(last, dict) or not isinstance(total, dict):
            return False
        latest = self._latest.get(thread_id)
        if latest is not None and latest[1] == total:
            earlier = latest[0] != turn_id
        else:
            earlier = (
                latest is None
                and thread_id == self._resumed_thread
                and turn_id is not None
                and turn_id == self._compacting_in
            )
            self._latest[thread_id] = (None if earlier else turn_id, total)
        return earlier and any(last.get(count) for count in _CALL_COUNTS)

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
