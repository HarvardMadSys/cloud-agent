"""A conversation's context events: what entered, left or changed its context.

What the platform or the CLI injected, the CLI's compactions, Kilo's prunes, model switches and
Claude Code's permission modes. Sizes appear only where they are recorded: a token rise or drop on
its own is never an event.
"""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 - Pydantic resolves the model fields.
from operator import itemgetter
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.carried_context import PLATFORM
from cloud_agent_shared.trajectory.facts import is_count, is_name

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from cloud_agent.domain.conversation_context import (
        ContextMark,
        ConversationTurn,
        Requests,
    )

EventKind = Literal["injection", "compaction", "prune", "model_switch", "mode"]
EVENT_KINDS: tuple[EventKind, ...] = ("injection", "compaction", "prune", "model_switch", "mode")
#: The newest are listed, and every compaction.
MAX_VIEW_EVENTS = 500

EventSupport = Literal["reported", "partly_reported", "not_reported"]


class ContextEvent(BaseModel):
    """One event, with the sizes its record carries and no others."""

    model_config = ConfigDict(extra="forbid")

    kind: EventKind
    #: Who produced it: ``platform_memory``, ``opencode_prune``, ``turn_settings``…
    source: str
    label: str | None = None
    names: list[str] = Field(default_factory=list)
    items: int | None = None
    job_id: str
    turn_no: int
    #: The step that tells of it. None for a change of the turn's own settings.
    span_id: str | None = None
    at: datetime | None = None
    chars: int | None = None
    #: The CLI's own count for a compaction, else an estimate from the characters.
    tokens: int | None = None
    before_tokens: int | None = None
    after_tokens: int | None = None
    #: The reported sizes of the requests just before and after a compaction. They show it, and do
    #: not prove it.
    observed_before: int | None = None
    observed_after: int | None = None
    #: The index of the first listed request after it.
    next_request: int | None = None
    #: A model switch's or mode change's two sides.
    from_value: str | None = None
    to_value: str | None = None
    #: From a retried attempt, so its turn's context did not keep it.
    superseded: bool = False
    copied: bool = False


class EventCapability(BaseModel):
    """Whether a runtime's records can show one kind of event, and why not."""

    model_config = ConfigDict(extra="forbid")

    runtime: str
    kind: EventKind
    support: EventSupport
    reason: str | None = None


_SUPPORT: dict[str, dict[EventKind, tuple[EventSupport, str | None]]] = {
    "claude-code": {
        "injection": ("partly_reported", "since_this_release"),
        "compaction": ("reported", None),
        "prune": ("not_reported", "claude_microcompact_unrecorded"),
        "model_switch": ("reported", "turn_settings"),
        # A mode the owner toggles inside the CLI is not stored.
        "mode": ("partly_reported", "claude_plan_tools"),
    },
    "codex": {
        "injection": ("partly_reported", "platform_only"),
        "compaction": ("reported", None),
        "prune": ("not_reported", "no_native_record"),
        "model_switch": ("reported", "turn_settings"),
        "mode": ("not_reported", "platform_fixed_mode"),
    },
    "pi": {
        "injection": ("partly_reported", "since_this_release"),
        "compaction": ("reported", None),
        "prune": ("not_reported", "no_native_record"),
        "model_switch": ("reported", "per_request"),
        "mode": ("not_reported", "platform_fixed_mode"),
    },
    "opencode": {
        "injection": ("partly_reported", "since_this_release"),
        "compaction": ("reported", None),
        "prune": ("not_reported", "opencode_prune_off"),
        "model_switch": ("reported", "turn_settings"),
        "mode": ("not_reported", "platform_fixed_mode"),
    },
}
_SUPPORT["kilo"] = {
    **_SUPPORT["opencode"],
    # 7.4.17 prunes before a request whose payload is too large; its end-of-turn prune is off.
    "prune": ("partly_reported", "kilo_payload_limit_only"),
}
_UNKNOWN: dict[EventKind, tuple[EventSupport, str | None]] = dict.fromkeys(
    EVENT_KINDS, ("not_reported", "unknown_runtime")
)


def event_capabilities(runtimes: Sequence[str]) -> list[EventCapability]:
    """The capability rows for the runtimes a conversation used."""
    return [
        EventCapability(runtime=runtime, kind=kind, support=support, reason=reason)
        for runtime in runtimes
        for kind, (support, reason) in _SUPPORT.get(runtime, _UNKNOWN).items()
    ]


#: What tells of a compaction, by runtime. The others report it as Claude Code does.
_COMPACTED_BY = {
    "codex": "codex_context_compaction",
    "kilo": "opencode_session_compacted",
    "opencode": "opencode_session_compacted",
}
_PLAN_TOOLS = {"EnterPlanMode": "plan_entered", "ExitPlanMode": "plan_exit_requested"}


def _short(value: Any) -> str | None:
    return value.strip()[:200] or None if is_name(value) else None


def _count(value: Any) -> int | None:
    return value if is_count(value) else None


def _read(mark: ContextMark, runtime: str | None) -> dict[str, Any] | None:
    """The kind of event that ``mark`` tells of and what it says, or None if it tells of none."""
    data = mark.data
    if mark.name in _PLAN_TOOLS:
        mode = _PLAN_TOOLS[mark.name]
        return {"kind": "mode", "source": "claude_plan_tool", "to_value": mode}
    if mark.name == "init":
        first = _short(data.get("permission_mode"))
        return (
            None if first is None else {"kind": "mode", "source": "claude_init", "to_value": first}
        )
    if mark.name.startswith(PLATFORM):
        names = data.get("names")
        return {
            "kind": "injection",
            "source": mark.name,
            "items": _count(data.get("items")),
            "names": [name[:120] for name in names if is_name(name)]
            if isinstance(names, list)
            else [],
            "chars": mark.chars,
            "tokens": mark.tokens,
        }
    if mark.name in ("context_injection", "context_prune"):
        injected = mark.name == "context_injection"
        return {
            "kind": "injection" if injected else "prune",
            "source": _short(data.get("source")) or "cli",
            "label": _short(data.get("label" if injected else "tool")),
            "chars": _count(data.get("chars")),
            "tokens": mark.tokens if injected else None,
        }
    if mark.compacts:
        report = data.get("compaction")
        report = report if isinstance(report, dict) else {}
        before, after = _count(report.get("pre_tokens")), _count(report.get("post_tokens"))
        return {
            "kind": "compaction",
            "source": _COMPACTED_BY.get(runtime or "", "cli_compact_boundary"),
            "label": _short(report.get("trigger")),
            "before_tokens": before,
            "after_tokens": after,
            "tokens": after - before if before is not None and after is not None else None,
        }
    return None


class _Told(NamedTuple):
    """Something that an attempt told, at its place in the log."""

    place: int
    span_id: str
    at: datetime | None
    #: The rest of the event.
    said: dict[str, Any]


def assemble_context_events(
    requests: Requests, marks: Iterable[ContextMark]
) -> tuple[list[ContextEvent], dict[str, int], int]:
    """The events in order (bounded), every kind's count, and how many were left out."""
    conversation = requests.conversation
    found: list[ContextEvent] = []
    told = _told_by_attempt(requests, marks)
    model: str | None = None
    mode: str | None = None
    for turn in conversation.turns:
        if turn.model and model and turn.model != model:
            found.append(
                ContextEvent(
                    kind="model_switch",
                    source="turn_settings",
                    from_value=model,
                    to_value=turn.model,
                    at=turn.created_at,
                    **_where(turn, requests, _first_index(turn, requests)),
                )
            )
        model = turn.model or model
        for attempt in turn.attempts:
            superseded = conversation.is_superseded(attempt.id)
            for place, span_id, at, said in sorted(told.get(attempt.id, ()), key=itemgetter(0)):
                if said["source"] == "claude_init":
                    if superseded or said["to_value"] == mode:
                        continue
                    before, mode = mode, said["to_value"]
                    if before is None:
                        continue
                    said["from_value"] = before
                index = requests.next_after(attempt.id, place)
                if said["kind"] == "compaction":
                    said["observed_before"] = _size(requests, index - 1)
                    said["observed_after"] = _size(requests, index)
                where = _where(turn, requests, index)
                found.append(
                    ContextEvent(span_id=span_id, at=at, superseded=superseded, **where, **said)
                )
    counts: dict[str, int] = dict.fromkeys(EVENT_KINDS, 0)
    for event in found:
        counts[event.kind] += not event.superseded
    early = max(0, len(found) - MAX_VIEW_EVENTS)
    listed = [event for event in found[:early] if event.kind == "compaction"] + found[early:]
    return listed, counts, len(found) - len(listed)


def _told_by_attempt(requests: Requests, marks: Iterable[ContextMark]) -> dict[int, list[_Told]]:
    """What the marks tell of, and the requests that ran on another model than the one before."""
    conversation = requests.conversation
    told: dict[int, list[_Told]] = {}
    for mark in marks:
        turn, _ = conversation.attempts[conversation.places[mark.attempt_id]]
        said = _read(mark, turn.runtime)
        if said is not None:
            told.setdefault(mark.attempt_id, []).append(
                _Told(mark.place, mark.span_id, mark.at, said)
            )
    attempt_id = previous = None
    for request in map(requests.__getitem__, requests.indices):
        if request.attempt_id != attempt_id:
            attempt_id, previous = request.attempt_id, None
        model = request.facts.get("model")
        if model and previous and model != previous:
            said = {"kind": "model_switch", "source": "request_usage"}
            said |= {"from_value": previous, "to_value": model}
            told.setdefault(attempt_id, []).append(
                _Told(request.place, request.span_id, request.at, said)
            )
        previous = model or previous
    return told


def _first_index(turn: ConversationTurn, requests: Requests) -> int:
    """The index of the first request that is not of an earlier turn, or one past the last."""
    if not turn.attempts:
        return requests.indices.stop
    return max(requests.conversation.first_request(turn.attempts[0].id), requests.indices.start)


def _size(requests: Requests, index: int) -> int | None:
    request = requests.get(index)
    return None if request is None else request.facts.get("prompt_tokens")


def _where(turn: ConversationTurn, requests: Requests, index: int) -> dict[str, Any]:
    """What every event says of its turn, and the request after it if that is listed."""
    return {
        "job_id": turn.job_id,
        "turn_no": turn.turn_no,
        "copied": turn.copied,
        "next_request": index if index in requests.indices else None,
    }
