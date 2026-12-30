"""Pure readings of the Codex app-server's notifications (0.145.0, 0.174.0)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent_host.cli_events.normalized_event import _payload_text
from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_shared.event_payloads import codex_usage_is_estimate

if TYPE_CHECKING:
    from cloud_agent_host.bounded_output import HeldOutput


#: What the owner reads when a request no longer fits the model. Codex's own words send them
#: to a new thread, and the session has Codex shorten this one instead.
_FULL = "The chat no longer fits the model's context window"
SHORTENED_TEXT = f"{_FULL}. Codex has shortened it: send your message again."
SHORTENING_STOPPED_TEXT = f"{_FULL}, and shortening it was stopped."
SHORTENING_FAILED_TEXT = f"{_FULL}, and Codex could not shorten it: "
#: Codex also shortens a thread by itself, before it passes the next message on.
OWN_SHORTENING_FAILED_TEXT = (
    "Codex has to shorten the chat before the model can go on, and could not: "
)
#: And when it does not fit after that. Codex keeps up to 20,000 tokens of the owner's messages,
#: which can be more than a small model takes.
NO_ROOM_TEXT = (
    f"{_FULL}, and shortening it was not enough. Send a shorter message, choose a model with a "
    "larger context window, or start a new task."
)


def is_full_context(error: Any) -> bool:
    """Whether a ``TurnError`` says that the thread no longer fits the model."""
    return isinstance(error, dict) and error.get("codexErrorInfo") == "contextWindowExceeded"


def read_history(printed: Any) -> dict[str, Any]:
    """What :data:`HISTORY_SCRIPT` printed; empty when it failed."""
    try:
        found = load_guest_json(printed)
    except (TypeError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def codex_error_text(error: dict[str, Any]) -> str:
    """A ``TurnError``'s message, less the address and request ids Codex appends to HTTP errors."""
    return str(error.get("message") or "").split(", url: ", 1)[0]


def message_turns(turns: list[Any]) -> list[Any]:
    """The turns of ``thread/read`` that ran a message, without those that shortened the thread.

    One that was stopped is kept with no item, after the turn that found the thread full.
    """
    kept = []
    full = False
    for turn in turns:
        fields = turn if isinstance(turn, dict) else {}
        types = [item.get("type") for item in fields.get("items") or [] if isinstance(item, dict)]
        shortened = "contextCompaction" in types or (full and not types)
        if "userMessage" in types or not shortened:
            kept.append(turn)
        full = is_full_context(fields.get("error"))
    return kept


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


#: The counts of a ``TokenUsageBreakdown`` that a model call can raise, each by the name
#: Codex's history file has for it.
_CALL_COUNTS = {
    "inputTokens": "input_tokens",
    "cachedInputTokens": "cached_input_tokens",
    "cacheWriteInputTokens": "cache_write_input_tokens",
    "outputTokens": "output_tokens",
    "reasoningOutputTokens": "reasoning_output_tokens",
}
_TOTAL_COUNTS = {**_CALL_COUNTS, "totalTokens": "total_tokens"}

#: Prints the latest total in a Codex history file, where Codex reads it for a resumed thread.
#: Also the model, if the last thing that happened was that Codex shortened the thread, or found
#: it too long for that: a turn with no message of the owner's. A quoted word inside a message is
#: escaped there, so the searches pass over it. A file beside the history says that the thread's
#: summary was replaced (:mod:`.moved_connection`). It is removed, so that it says so once. The
#: connection that the home around the history names is printed too.
HISTORY_SCRIPT = r"""
import json, mmap, os, pathlib, sys

total = shortened_on = None
with open(sys.argv[1], "rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as text:

    def payload_at(found):
        start, end = text.rfind(b"\n", 0, found) + 1, text.find(b"\n", found)
        return json.loads(text[start : end if end >= 0 else len(text)])["payload"]

    start = len(text)
    while (found := text.rfind(b'"token_count"', 0, start)) >= 0:
        start = text.rfind(b"\n", 0, found) + 1
        try:
            payload = payload_at(found)
            if payload["type"] == "token_count" and payload["info"]:
                total = payload["info"]["total_token_usage"]
                break
        except (KeyError, RecursionError, TypeError, ValueError):
            continue
    turn, model = text.rfind(b'"type":"task_started"'), text.rfind(b'"type":"turn_context"')
    if turn >= 0 and model >= 0 and text.find(b'"type":"user_message"', turn) < 0:
        full = text.find(b'"codex_error_info":"context_window_exceeded"', turn)
        if text.find(b'"type":"compacted"', turn) >= 0 or full >= 0:
            try:
                shortened_on = payload_at(model)["model"]
            except (KeyError, RecursionError, TypeError, ValueError):
                pass
found = {"total": total, "shortened_on": shortened_on}
try:
    os.unlink(sys.argv[1] + ".summary-replaced")
    found["summary_replaced"] = True
except OSError:
    pass
for folder in pathlib.Path(sys.argv[1]).parents:
    try:
        found["connection"] = (folder / ".cloud-agent-model-connection").read_text()
        break
    except (OSError, ValueError):
        continue
print(json.dumps(found))
"""


def _total(counts: dict[str, Any]) -> str:
    """A thread's total, to compare. A version that lacks a count leaves it out."""
    return json.dumps([counts.get(name) or 0 for name in _TOTAL_COUNTS])


class CodexTurnUsage:
    """What tells one turn's model calls from another's, kept for the process.

    A subagent's model calls count only while the turn that spawned it is running. A report
    Codex repeats in a later turn is the earlier turn's call.
    """

    def __init__(self, held: HeldOutput) -> None:
        """Start knowing of no subagent and of no call; ``held`` counts what is kept of them."""
        self._held = held
        self._spawned_in: dict[str, str] = {}
        #: The turn that first reported each thread's latest total, and that total, both as JSON.
        self._latest: dict[str, tuple[str, str]] = {}

    def resumed(self, thread_id: str, counts: Any) -> None:
        """Take the total ``thread_id`` had before this process, as its history has it."""
        if isinstance(counts, dict):
            total = {name: counts.get(stored) for name, stored in _TOTAL_COUNTS.items()}
            self._keep_latest(thread_id, json.dumps(None), _total(total))

    def _keep_latest(self, thread_id: str, turn: str, total: str) -> None:
        self._held.hold_new(thread_id, self._latest)
        self._held.change(added=turn + total, dropped="".join(self._latest.get(thread_id, ())))
        self._latest[thread_id] = (turn, total)

    def restated(self, params: dict[str, Any]) -> bool:
        """Whether this report repeats a call of an earlier turn; asked once for each report.

        Codex reports the latest call again when the provider begins to answer a request, and
        when an answer fails. So a turn whose first request compacts the chat, or gets no whole
        answer, starts with the turn before's last call. A call always raises some count of the
        total, unless its endpoint reported none: that one has no count in ``last`` either, and
        is no repeat.
        """
        thread_id, turn_id = params.get("threadId"), params.get("turnId")
        usage = params.get("tokenUsage")
        if not isinstance(thread_id, str) or not isinstance(usage, dict):
            return False
        last, total = usage.get("last"), usage.get("total")
        if not isinstance(last, dict) or not isinstance(total, dict):
            return False
        turn, counts = json.dumps(turn_id), _total(total)
        latest = self._latest.get(thread_id)
        if latest is None or latest[1] != counts:
            self._keep_latest(thread_id, turn, counts)
            return False
        return latest[0] != turn and any(last.get(count) for count in _CALL_COUNTS)

    def spawned(self, thread_id: str, turn_id: str | None) -> None:
        """Record that ``thread_id`` was spawned in ``turn_id`` (the first time seen)."""
        if turn_id and thread_id not in self._spawned_in:
            self._held.hold(thread_id + turn_id)
            self._spawned_in[thread_id] = turn_id

    def counted(
        self, params: dict[str, Any], active_turn: str | None, owner: dict[str, str]
    ) -> dict[str, Any] | None:
        """A usage event's payload, marked as ``owner``'s, or ``None`` if it counts nowhere."""
        thread_turn = (
            self._spawned_in.get(str(params.get("threadId"))) if owner else params.get("turnId")
        )
        usage = _turn_usage(params, active_turn=active_turn, thread_turn=thread_turn)
        return {**usage, **owner} if usage else None
