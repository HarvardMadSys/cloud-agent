"""Message parts of the OpenCode/Kilo HTTP bridge, turned into turn events.

The part-level pieces of :class:`~cloud_agent_host.runtimes.http_bridge.session.HttpAgentLiveSession`:
a tool part's call, a running command's output, an answer's preview, and the Context events: a
text part of a *user* message marked ``synthetic`` is text the server injected itself, and a
completed tool part re-sent with ``state.time.compacted`` is the server pruning that output from
context.
"""

from __future__ import annotations

import io
import json
import math
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.bounded_output import HeldOutput
from cloud_agent_host.cli_events.harness_event import LINE, HarnessEvent
from cloud_agent_host.cli_events.normalized_event import (
    CONTEXT_TEXT_CHARS,
    LIFECYCLE,
    RAW,
    RAW_TEXT_CHARS,
    TOOL_USE,
    context_payload,
    cut_by_runner,
    raw_payload,
    reported_compaction,
)
from cloud_agent_host.cli_events.reply_preview import ReplyPreview
from cloud_agent_host.runtimes.base import merged_mcp_server

if TYPE_CHECKING:
    from cloud_agent_host.runtimes.http_bridge.session import HttpAgentLiveTurn


def tool_call_event(
    part: dict[str, Any], state: dict[str, Any], call_id: str, line: str
) -> HarnessEvent:
    """The call a tool part stands for, with the input its state carries."""
    return HarnessEvent(
        TOOL_USE,
        {
            "name": part.get("tool"),
            "id": call_id,
            "input": state.get("input"),
            # Both servers name a relay tool `session_<alias>__<tool>`.
            **merged_mcp_server(part.get("tool"), separator="_"),
        },
        raw_line=line,
    )


def compaction_event(summary: str, trigger: str | None, line: str) -> HarnessEvent:
    """A finished compaction: the milestone every runtime reports, with its summary."""
    payload: dict[str, Any] = {
        "phase": "compact_boundary",
        "compaction": reported_compaction(trigger=trigger),
        "completed": True,
    }
    if summary:
        # What the next request carries in place of the compacted history.
        payload["summary_text"] = summary
        payload["summary_chars"] = len(summary)
    return HarnessEvent(
        LIFECYCLE, cut_by_runner(payload, summary_text=CONTEXT_TEXT_CHARS), raw_line=line
    )


def retry_event(status: Any, line: str) -> HarnessEvent | None:
    """The notice that a failed model request is sent again, as Claude Code's adapter reports it.

    ``next`` is a time in Unix milliseconds. Kilo's ``offline`` has neither a time nor a
    number, and the attempt 0 after it only says that Kilo found a network again.
    """
    status = status if isinstance(status, dict) else {}
    attempt, next_try = status.get("attempt"), status.get("next")
    payload: dict[str, Any] = {"phase": "api_retry"}
    if status.get("type") == "retry" and isinstance(attempt, int) and attempt > 0:
        payload["attempt"] = attempt
        # NaN, infinity and a number no clock reaches are no time.
        if isinstance(next_try, (int, float)) and 0 < next_try < 1e15:
            payload["retry_delay_ms"] = max(0, round(next_try - time.time() * 1000))
    elif status.get("type") != "offline":
        return None
    message = status.get("message")
    if isinstance(message, str) and message:
        payload["message"] = message
    return HarnessEvent(LIFECYCLE, cut_by_runner(payload, message=500), raw_line=line)


#: The CLIs' names in messages to the owner.
_AGENTS = {"opencode": "OpenCode", "kilo": "Kilo"}
#: Why the turn's last answer was cut off, for its owner, as ACP agents and pi say it.
_OUTPUT_LIMIT = "{agent} stopped: the answer reached the model's output limit."
_STREAM_ENDED = (
    "{agent} stopped: the model provider's response ended before the answer was complete."
)


def cut_off(step: dict[str, Any], runtime: str) -> str | None:
    """Why the answer whose ``step-finish`` part this is was cut off, if it was.

    A response that broke off has no finish reason, which OpenCode calls ``unknown`` and
    Kilo ``other``. Both use the same word for a reason they do not know, but such a
    response came to its end and so to the provider's token counts.
    """
    if step.get("reason") == "length":
        return _OUTPUT_LIMIT.format(agent=_AGENTS[runtime])
    tokens = step.get("tokens")
    tokens = tokens if isinstance(tokens, dict) else {}
    cache = tokens.get("cache")
    cache = cache if isinstance(cache, dict) else {}
    counts = [tokens.get(kind) for kind in ("input", "output", "reasoning")]
    counted = any([*counts, cache.get("read"), cache.get("write")])
    if step.get("reason") in ("unknown", "other") and not counted:
        return _STREAM_ENDED.format(agent=_AGENTS[runtime])
    return None


class TextPart:
    """One text part as far as it is written.

    A delta costs only its own length, however long the text is.
    """

    def __init__(self, message_id: str, text: str) -> None:
        self.message_id = message_id
        self._written = io.StringIO()
        self._written.write(text)
        #: Whether the turn's preview holds exactly this text, so that a delta extends both.
        self.previewed = False

    @property
    def text(self) -> str:
        """The whole text so far."""
        return self._written.getvalue()

    def extend(self, delta: str) -> None:
        """Add what the server wrote next."""
        self._written.write(delta)


def answer_preview(
    turn: HttpAgentLiveTurn, part_id: str, *, ended: bool, line: str, delta: str | None = None
) -> HarnessEvent:
    """Preview a text part, if it is already known to be the assistant's answer.

    ``delta`` is what the part has just been extended by; without it, its text may be another.

    A part marked ``synthetic`` never is, even in the assistant's message: Kilo 7.4.17
    writes its "Initializing snapshot…" spinner there, then removes it.
    """
    part = turn.text_parts[part_id]
    held, part.previewed = part.previewed, False
    if turn.message_roles.get(part.message_id) != "assistant" or turn.context.is_synthetic(part_id):
        return HarnessEvent(LINE, raw_line=line)
    if held and delta is not None:
        piece = turn.preview.add(part_id, delta)
    else:
        piece = turn.preview.grow_to(part_id, part.text)
    part.previewed = True
    if piece is None and ended:
        # A finished part may sit before a long tool call; show all of it.
        piece = turn.preview.flush(part_id)
    if piece is None:
        return HarnessEvent(LINE, raw_line=line)
    return HarnessEvent(RAW, piece, raw_line=line)


class RunningOutput:
    """Which updates of the running calls are stored, and when.

    Each repeats all that its command has printed. A call's first output goes out at once, the
    rest at most once per :attr:`ReplyPreview.INTERVAL_S`: of those that come sooner, the newest
    waits until it is due. After one whose cut took the newest output none is stored: what later
    ones store would lack theirs too.
    """

    def __init__(self) -> None:
        #: When the next update of each running call is due.
        self._due: dict[str, float] = {}
        #: The newest update of a call that came too soon: its row, and whether that is cut.
        self._waiting: dict[str, tuple[dict[str, Any], bool]] = {}
        self._held = HeldOutput("commands' output")

    def due(self, call_id: str, state: dict[str, Any], line: str) -> bool:
        """Whether to store this update now; one that came too soon waits for :meth:`overdue`."""
        now = time.monotonic()
        due = self._due.get(call_id, now)
        if due == math.inf:
            return False
        self._drop(call_id)
        metadata = state.get("metadata")
        output = metadata.get("output") if isinstance(metadata, dict) else None
        cut = isinstance(output, str) and _cut_short(output, line)
        if now < due:
            row = raw_payload(line)
            self._held.hold(row["text"])
            self._waiting[call_id] = row, cut
            return False
        # An empty output is sent as the command starts, often a moment before its first line,
        # which must not wait.
        if output != "":
            self._stored(call_id, now, cut=cut)
        return True

    def overdue(self) -> list[dict[str, Any]]:
        """The rows of the waiting updates that are due now, though no other followed them."""
        now = time.monotonic()
        rows = []
        for call_id in [call for call in self._waiting if now >= self._due[call]]:
            row, cut = self._waiting[call_id]
            self._drop(call_id)
            self._stored(call_id, now, cut=cut)
            rows.append(row)
        return rows

    def ended(self, call_id: str) -> None:
        """Forget a call that no longer runs."""
        self._due.pop(call_id, None)
        self._drop(call_id)

    def _stored(self, call_id: str, now: float, *, cut: bool) -> None:
        self._due[call_id] = math.inf if cut else now + ReplyPreview.INTERVAL_S

    def _drop(self, call_id: str) -> None:
        if (waiting := self._waiting.pop(call_id, None)) is not None:
            self._held.release(waiting[0]["text"])


def _cut_short(output: str, line: str) -> bool:
    """Whether what a row keeps of ``line`` lacks some of ``output``.

    A long command after the output can fill the line as well.
    """
    return len(output) > RAW_TEXT_CHARS or json.dumps(output) not in line[:RAW_TEXT_CHARS]


class ContextRecords:
    """The synthetic text parts and pruned tool outputs one bridge turn saw."""

    def __init__(self, held: HeldOutput) -> None:
        #: Synthetic text parts, and whether each was already reported. The turn counts a
        #: part's id with its kind.
        self._synthetic: dict[str, bool] = {}
        #: Tool calls whose output the server pruned this turn, which ``held`` counts.
        self._pruned: set[str] = set()
        self._held = held

    def is_synthetic(self, part_id: str) -> bool:
        """Whether the server marked this text part as its own."""
        return part_id in self._synthetic

    def text_part(
        self, part: dict[str, Any], part_id: str, turn: HttpAgentLiveTurn
    ) -> HarnessEvent | None:
        """The injection a synthetic text part is, once its owner is the user."""
        if part.get("synthetic") is not True:
            return None
        self._synthetic.setdefault(part_id, False)
        return self._injection(part_id, turn)

    def pending(self, turn: HttpAgentLiveTurn) -> list[HarnessEvent]:
        """Synthetic parts whose owner was not known when they arrived."""
        return [
            injection
            for part_id in list(self._synthetic)
            if (injection := self._injection(part_id, turn)) is not None
        ]

    def tool_part(
        self, runtime: str, part: dict[str, Any], call_id: str, line: str
    ) -> HarnessEvent | None:
        """A prune, when the server re-sent a completed tool part as compacted."""
        state = part.get("state")
        state = state if isinstance(state, dict) else {}
        timing = state.get("time")
        if state.get("status") != "completed" or not (
            isinstance(timing, dict) and timing.get("compacted")
        ):
            return None
        if call_id in self._pruned:
            return HarnessEvent(RAW, raw_payload(line), raw_line=line)
        self._held.hold(call_id)
        self._pruned.add(call_id)
        return HarnessEvent(
            LIFECYCLE,
            {
                "phase": "context_prune",
                "source": f"{runtime}_prune",
                "tool": str(part.get("tool") or "")[:120],
                "call_id": call_id[:256],
                "chars": len(str(state.get("output") or "")),
            },
            raw_line=line,
        )

    def _injection(self, part_id: str, turn: HttpAgentLiveTurn) -> HarnessEvent | None:
        part = turn.text_parts.get(part_id)
        if part is None or self._synthetic.get(part_id):
            return None
        if turn.message_roles.get(part.message_id) != "user" or not (text := part.text).strip():
            return None
        self._synthetic[part_id] = True
        return HarnessEvent(
            LIFECYCLE,
            context_payload(
                text,
                phase="context_injection",
                source="server_synthetic_part",
                label="synthetic",
            ),
        )
