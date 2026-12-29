"""Derive one attempt's context profile from its stored event ledger.

It adds no measurement of its own. *Prompt tokens* is a request's whole input
(uncached + cache read + cache write): the size of the context the model was given
at that request, never the live occupancy of the CLI's window, which no pinned CLI
streams. A window is kept only when a CLI reported it, and a compaction is only one
the CLI reported: a falling request size is not one. Content and prefix sizes are
estimates from character counts, an undercount where a preview was clipped. No request
has an empty input, so a reported size of zero is one the endpoint left out: it is kept
as unknown, never as 0.

What each runtime reports:

- Claude Code: ``usage`` + ``usage_id`` on assistant block events (repeated on each
  block of a response), ``compact_boundary``, and ``context_windows`` on the result. The
  blocks hold the output as the call began. A ``usage`` event of the same id brings the whole
  output, and the input size where the call began without one.
- Codex: one ``usage`` event per call the host counted, whose ``usage_id`` starts with
  ``codex:`` and whose input already includes the cache. A call it did not count is a
  ``thread/tokenUsage/updated`` raw event, as every call was before the host counted them:
  a subagent's from an earlier turn, or one of an earlier turn that Codex replays as it
  resumes, which is no request of this attempt. Codex's own estimate of the context, sent
  after compacting, is no request either. ``contextCompaction`` items.
- pi: one ``usage`` event per assistant message, and ``compact_boundary``.
- OpenCode and Kilo: one ``usage`` event per model request, whose ``usage_id`` starts with
  ``step:``, a compaction's included, and ``compact_boundary``. Earlier chats hold them as
  ``step-finish`` parts and ``session.compacted`` in raw events.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any, Literal

from cloud_agent.context.context_running import (
    POINT_CATEGORIES,
    RunningContent,
    RunningTiming,
    event_tokens,
)
from cloud_agent_shared.event_payloads import codex_usage_is_estimate
from cloud_agent_shared.model_request import MODEL_REQUEST
from cloud_agent_shared.step_usage import STEP_USAGE_ID
from cloud_agent_shared.text_tokens import ESTIMATE_BASIS, estimate_from_counts
from cloud_agent_shared.trajectory.stages import STAGE

#: A semantic change bumps this so every stored profile is rebuilt from the ledger.
CONTEXT_PROFILE_VERSION = 10
#: No runtime counts this far. A larger number is stored with its event, but the sums of such
#: counts fit no column.
_MAX_COUNT = 2**53
#: Request points one attempt keeps: past it, the first and last halves. Peaks and
#: counts still see every request.
MAX_ATTEMPT_POINTS = 2_000
#: Compactions one attempt keeps in detail. Counted beyond that.
MAX_ATTEMPT_COMPACTIONS = 200
#: Turn-start context reads one attempt notes (one per turn is usual).
MAX_ATTEMPT_SNAPSHOTS = 20
#: Context events one attempt keeps (injections, prunes, modes); counted beyond.
MAX_ATTEMPT_EVENTS = 200
#: Distinct request prefixes one attempt keeps (the agent's, delegated agents');
#: counted beyond.
MAX_ATTEMPT_PREFIXES = 20
#: Names one platform injection lists (skills, attachments); counted beyond.
MAX_INJECTION_NAMES = 20

ContentCategory = Literal[
    "user_messages",
    "assistant",
    "reasoning",
    "tool_calls",
    "tool_results",
    "compaction_summary",
    "injected",
    "skills",
]
CONTENT_CATEGORIES: tuple[ContentCategory, ...] = (
    "user_messages",
    "assistant",
    "reasoning",
    "tool_calls",
    "tool_results",
    "compaction_summary",
    "injected",
    "skills",
)
#: A Claude block's kind, for its streaming time.
_BLOCK_KIND = {"thinking": "reasoning", "message": "text", "tool_use": "toolarg"}
#: Lifecycle phases whose stored text the conversation carries forward.
_CARRIED_PHASES: dict[str, ContentCategory] = {
    "compaction_summary": "compaction_summary",
    "context_injection": "injected",
}
_PLAN_TOOLS = {"EnterPlanMode": "plan_entered", "ExitPlanMode": "plan_exit_requested"}
_CONTENT_EVENT: dict[str, ContentCategory] = {
    "message": "assistant",
    "thinking": "reasoning",
    "tool_use": "tool_calls",
    "tool_result": "tool_results",
    # Sent while the turn ran; the turn's own prompt is the job's ``task_prompt``.
    "user_message": "user_messages",
}
CompactionSource = Literal[
    "cli_compact_boundary",
    "codex_context_compaction",
    "codex_thread_compacted",
    "opencode_session_compacted",
]

_CODEX_COMPACTION_ITEM = "contextCompaction"
#: Starts the ``usage_id`` of a Codex call, which ends with its thread's running total.
_CODEX_USAGE_ID = "codex:"


def _count(value: Any) -> int | None:
    """A non-negative whole count, or None for anything else (never a guess)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 <= value <= _MAX_COUNT or value != int(value):
        return None
    return int(value)


def _label(value: Any, limit: int) -> str:
    """A short identifier from a stored payload: text only, bounded."""
    return value.strip()[:limit] if isinstance(value, str) else ""


def _iso(value: datetime | str | None) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return value if isinstance(value, str) else None


@dataclass
class _Request:
    """One model request, in the order a stored profile's point holds its fields."""

    seq: int
    event_id: int | None
    at: str | None
    #: None when the endpoint reported no size; the three parts are unknown with it.
    prompt: int | None
    cache_read: int | None
    cache_write: int | None
    uncached: int | None
    output: int | None
    window: int | None = None
    model: str | None = None
    #: Recorded content before this request, by ``POINT_CATEGORIES`` (estimate).
    categories: list[int] | None = None
    #: A completed compaction happened earlier in this attempt.
    compacted: bool = False
    #: The provider's id for this response, where the CLI reports it (Claude).
    usage_id: str | None = None

    def point(self) -> list[Any]:
        """The compact array a stored profile holds per request."""
        return [getattr(self, field.name) for field in fields(self)]


#: The fields of a stored request point, in order.
POINT_FIELDS = (
    "seq",
    "event_id",
    "at",
    "prompt_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "uncached_input_tokens",
    "output_tokens",
    "context_window",
    "model",
    "categories",
    "compacted_in_attempt",
    "usage_id",
)


#: (prompt, cache read, cache write, uncached), all unknown when none was reported.
_InputParts = tuple[int | None, int | None, int | None, int | None]
_UNSIZED: _InputParts = (None, None, None, None)


def _split_request(*, uncached: Any, read: Any, write: Any) -> _InputParts | None:
    """The request's input where the uncached count excludes the cache; None without one."""
    base = _count(uncached)
    if base is None:
        return None
    cache_read, cache_write = _count(read), _count(write)
    prompt = base + (cache_read or 0) + (cache_write or 0)
    return (prompt, cache_read, cache_write, base) if prompt else _UNSIZED


def _anthropic_request(usage: Mapping[str, Any]) -> _InputParts | None:
    """The request's input from Anthropic-shaped usage."""
    return _split_request(
        uncached=usage.get("input_tokens"),
        read=usage.get("cache_read_input_tokens"),
        write=usage.get("cache_creation_input_tokens"),
    )


@dataclass
class _Compaction:
    seq: int
    event_id: int | None
    at: str | None
    source: CompactionSource
    trigger: str | None = None
    pre_tokens: int | None = None
    post_tokens: int | None = None
    #: None when the stored record cannot say whether it finished.
    completed: bool | None = True
    turn_key: str | None = None

    def record(self) -> dict[str, Any]:
        """The stored form, without the reducer-internal turn key."""
        return {
            "seq": self.seq,
            "event_id": self.event_id,
            "at": self.at,
            "source": self.source,
            "trigger": self.trigger,
            "pre_tokens": self.pre_tokens,
            "post_tokens": self.post_tokens,
            "completed": self.completed,
        }


def _report_fields(report: Any) -> dict[str, Any]:
    if not isinstance(report, Mapping):
        return {}
    trigger = report.get("trigger")
    return {
        "trigger": trigger if isinstance(trigger, str) and trigger else None,
        "pre_tokens": _count(report.get("pre_tokens")),
        "post_tokens": _count(report.get("post_tokens")),
    }


class ContextProfileAccumulator:
    """Reduce one attempt's events, added in ledger sequence order."""

    def __init__(self, *, attempt_id: int, job_id: str) -> None:
        self.attempt_id = attempt_id
        self.job_id = job_id
        self.sources: set[str] = set()
        self.main_model: str | None = None
        self.windows: dict[str, int] = {}
        self.subagent_requests = 0
        self.subagent_peak: int | None = None
        #: Delegated agents' requests, kept only for their summed sizes.
        self._subagent_list: list[_Request] = []
        self.unparsed_raw = 0
        self._requests: list[_Request] = []
        self._by_usage_id: dict[str, _Request] = {}
        #: The newest Claude request while its size is unknown and its answer still streams.
        self._streaming: _Request | None = None
        #: The running total and the input of each Codex thread's newest call ("" is the
        #: conversation's own thread).
        self._codex_calls: dict[str, tuple[str, int]] = {}
        #: The turns the conversation's own Codex thread started in this attempt.
        self._codex_turns: set[str] = set()
        #: The turn that a raw report named for a request, by the request's sequence number.
        self._codex_request_turns: dict[int, str] = {}
        self._seen_parts: set[str] = set()
        self._compactions: list[_Compaction] = []
        self._compaction_items: set[str] = set()
        self._codex_compacted_turns: set[str] = set()
        self._opencode_trigger: str | None = None
        #: Recorded content per category: chars, its ASCII and CJK counts, items.
        self._content = {category: [0, 0, 0, 0] for category in CONTENT_CATEGORIES}
        self.truncated = False
        self._running = RunningContent()
        self._timing = RunningTiming()
        #: Streaming time of the main agent's Claude blocks: ms, blocks.
        self._blocks = {"reasoning": [0, 0], "text": [0, 0], "toolarg": [0, 0]}
        #: The main agent's last call was ``Skill``: injected text is its body.
        self._after_skill = False
        self._events: list[dict[str, Any]] = []
        self._events_seen = 0
        #: The CLI's own context snapshots of this attempt, without entries.
        self._snapshots: list[dict[str, Any]] = []
        self._snapshot_window: int | None = None
        #: Distinct request prefixes, without the tools' names (those stay on the event).
        self._prefixes: list[dict[str, Any]] = []
        self._prefix_fingerprints: set[str] = set()
        self._prefixes_seen = 0

    def extend(self, events: Iterable[Mapping[str, Any]]) -> None:
        """Fold a page of events into the attempt."""
        for event in events:
            self.add(event)

    def add(self, event: Mapping[str, Any]) -> None:
        """Fold one next-sequence event into the attempt. A stage of its startup is no part of it."""
        if event.get("event_type") != STAGE:
            self._add(event)

    def _add(self, event: Mapping[str, Any]) -> None:
        payload = event.get("payload")
        payload = payload if isinstance(payload, Mapping) else {}
        event_type = str(event.get("event_type") or "")
        meta = (int(event.get("seq") or 0), _count(event.get("id")), _iso(event.get("created_at")))
        subagent = bool(payload.get("parent_tool_use_id") or payload.get("agent_thread_id"))
        self._timing.event(event_type, event.get("created_at"), payload.get("tool_id"))
        if not subagent:
            self._follow_answer(event_type, payload.get("usage_id"))
            self._block(event_type, payload.get("block_ms"))
        if event_type == "lifecycle":
            if not (subagent and payload.get("phase") in ("context_injection", "context_prune")):
                # A delegated agent's own context is not the conversation's.
                self._lifecycle(payload, meta)
            carried = _CARRIED_PHASES.get(str(payload.get("phase") or ""))
            if carried is None and payload.get("phase") == "compact_boundary":
                # pi's completed compaction carries its summary on the event.
                carried = "compaction_summary" if payload.get("text_chars") else None
            if carried == "injected" and self._after_skill:
                carried = "skills"  # the body of the skill just called
            if carried is not None and not subagent:
                self._add_content(carried, payload, chars_key="text_chars")
        elif event_type == "error":
            self._windows(payload.get("context_windows"))
        elif event_type == "usage":
            self._usage(payload, meta, subagent=subagent)
        elif event_type == "raw":
            self._raw(payload, meta)
        if event_type in _CONTENT_EVENT:
            self._claude_usage(payload, meta, subagent=subagent)
            if not subagent:
                self._add_content(_CONTENT_EVENT[event_type], payload)
        if not subagent:
            self._main_tool(event_type, payload.get("tool_name"), meta)

    def _follow_answer(self, event_type: str, usage_id: Any) -> None:
        """Note the end of a streaming answer: anything but its own blocks and raw records.

        A model request that ends is no sign of it: it can be another one, sent beside the answer.
        """
        if self._streaming is None or event_type in ("raw", MODEL_REQUEST):
            return
        if event_type not in _CONTENT_EVENT or usage_id != self._streaming.usage_id:
            self._streaming = None

    def _main_tool(
        self, event_type: str, tool: Any, meta: tuple[int, int | None, str | None]
    ) -> None:
        """Plan-mode calls are mode events; text after a ``Skill`` call is its body."""
        if event_type in {"tool_use", "message", "thinking", "user_message"}:
            self._after_skill = event_type == "tool_use" and tool == "Skill"
        if event_type == "tool_use" and isinstance(tool, str) and tool in _PLAN_TOOLS:
            self._event(meta, kind="mode", source="claude_plan_tool", mode=_PLAN_TOOLS[tool])

    def _record(self, request: _Request, *, subagent: bool, after_output: bool = True) -> None:
        if subagent:
            self.subagent_requests += 1
            self.subagent_peak = _peak([self.subagent_peak, request.prompt])
            self._subagent_list.append(request)
            return
        request.categories = self._running.point(output_after_usage=after_output)
        request.compacted = self._running.compacted
        self._requests.append(request)

    def _claude_usage(
        self,
        payload: Mapping[str, Any],
        meta: tuple[int, int | None, str | None],
        *,
        subagent: bool,
    ) -> None:
        usage = payload.get("usage")
        if not isinstance(usage, Mapping) or payload.get("usage_scope") == "attempt":
            return
        parts = _anthropic_request(usage)
        if parts is None:
            return
        self.sources.add("claude_usage")
        usage_id = payload.get("usage_id")
        key = f"{'sub' if subagent else 'main'}:{usage_id}" if usage_id else None
        known = self._by_usage_id.get(key) if key else None
        output = _count(usage.get("output_tokens"))
        if known is not None:
            # Later blocks of the same response repeat its usage; the output
            # count may have grown, the input cannot have.
            if output is not None:
                known.output = max(known.output or 0, output)
            return
        request = _Request(*meta, *parts, output)
        if key:
            self._by_usage_id[key] = request
        if isinstance(usage_id, str) and usage_id:
            request.usage_id = usage_id[:128]
        # Claude reports usage on the first block of the answer, before it.
        self._record(request, subagent=subagent, after_output=False)
        if not subagent and request.prompt is None:
            self._streaming = request

    def _claude_end(self, payload: Mapping[str, Any]) -> None:
        """Take what a call reported as it ended: its output, and its input size if it had none."""
        usage = payload.get("usage")
        known = self._by_usage_id.get(f"main:{payload.get('usage_id')}")
        if known is None or not isinstance(usage, Mapping):
            return
        output = _count(usage.get("output_tokens"))
        if output is not None:
            known.output = max(known.output or 0, output)
        if known.prompt is not None:
            return
        parts = _anthropic_request(usage) or _UNSIZED
        known.prompt, known.cache_read, known.cache_write, known.uncached = parts

    def _usage(
        self,
        payload: Mapping[str, Any],
        meta: tuple[int, int | None, str | None],
        *,
        subagent: bool,
    ) -> None:
        """Read a ``usage`` event by the rule of the runtime that sent it."""
        usage_id = payload.get("usage_id")
        if isinstance(usage_id, str) and usage_id.startswith(_CODEX_USAGE_ID):
            self._codex_call(
                payload,
                meta,
                thread=payload.get("agent_thread_id"),
                total=usage_id.rpartition(":")[2],
            )
            return
        if isinstance(usage_id, str) and usage_id.startswith(STEP_USAGE_ID):
            if usage_id not in self._seen_parts:
                self._split_usage(payload, meta, source="opencode_step", subagent=subagent)
            self._seen_parts.add(usage_id)
            return
        self._split_usage(payload, meta, source="pi_usage", subagent=False)
        self._claude_end(payload)

    def _split_usage(
        self,
        payload: Mapping[str, Any],
        meta: tuple[int, int | None, str | None],
        *,
        source: str,
        subagent: bool,
    ) -> None:
        """Record a request whose report counts the cache beside the input."""
        parts = _split_request(
            uncached=payload.get("input_tokens"),
            read=payload.get("cache_read_tokens"),
            write=payload.get("cache_write_tokens"),
        )
        if parts is None:
            return
        self.sources.add(source)
        model = payload.get("model")
        self._record(
            _Request(
                *meta,
                *parts,
                _count(payload.get("output_tokens")),
                model=model[:256] if isinstance(model, str) and model else None,
            ),
            subagent=subagent,
        )

    def _codex_report(
        self, params: Mapping[str, Any], meta: tuple[int, int | None, str | None], *, thread: Any
    ) -> None:
        """Read a call from Codex's own notification, unless it is of an earlier turn."""
        usage = params.get("tokenUsage")
        last = usage.get("last") if isinstance(usage, Mapping) else None
        if not isinstance(usage, Mapping) or not isinstance(last, Mapping):
            return
        if codex_usage_is_estimate(usage):
            return
        total = usage.get("total")
        named = _count(total.get("totalTokens")) if isinstance(total, Mapping) else None
        self._codex_call(
            {
                "input_tokens": last.get("inputTokens"),
                "cache_read_tokens": last.get("cachedInputTokens"),
                "cache_write_tokens": last.get("cacheWriteInputTokens"),
                "output_tokens": last.get("outputTokens"),
                "context_window": usage.get("modelContextWindow"),
            },
            meta,
            thread=thread,
            total=str(named) if named is not None else json.dumps([total, last], sort_keys=True),
            turn=str(params.get("turnId") or ""),
        )

    def _codex_call(
        self,
        counts: Mapping[str, Any],
        meta: tuple[int, int | None, str | None],
        *,
        thread: Any,
        total: str,
        turn: str = "",
    ) -> None:
        """Record one Codex call, whose input already includes cache reads and writes.

        Codex reports a call again, with its thread's same total, on a rate-limit update. A
        call without counts leaves the total as it was too, but its input is 0. So is that of
        an estimate the host once stored as a call, before it kept the window.
        """
        agent = str(thread or "")
        prompt = _count(counts.get("input_tokens"))
        if prompt is None:
            return
        known, known_prompt = self._codex_calls.get(agent, (None, None))
        old_estimate = not prompt and "context_window" not in counts
        if known == total and (prompt == known_prompt or old_estimate):
            return
        self._codex_calls[agent] = (total, prompt)
        if not agent and self._of_earlier_turn(turn):
            return
        self.sources.add("codex_token_usage")
        read = _count(counts.get("cache_read_tokens"))
        write = _count(counts.get("cache_write_tokens"))
        cache_parts = (read or 0) + (write or 0)
        uncached = prompt - cache_parts if read is not None and cache_parts <= prompt else None
        parts = (prompt, read, write, uncached) if prompt else _UNSIZED
        output = _count(counts.get("output_tokens"))
        if turn and not agent:
            self._codex_request_turns[meta[0]] = turn
        self._record(
            _Request(*meta, *parts, output, window=_count(counts.get("context_window")) or None),
            subagent=bool(agent),
        )

    def _of_earlier_turn(self, turn: str) -> bool:
        """Whether a report names a turn that did not start in this attempt, once one has."""
        return bool(turn and self._codex_turns and turn not in self._codex_turns)

    def _codex_turn_started(self, turn: str) -> None:
        """Drop what Codex replayed of earlier turns before this attempt's turn started."""
        self._codex_turns.add(turn)
        self._requests = [
            request
            for request in self._requests
            if not self._of_earlier_turn(self._codex_request_turns.get(request.seq, ""))
        ]

    def _opencode_step(
        self, part: Mapping[str, Any], meta: tuple[int, int | None, str | None]
    ) -> None:
        part_id = str(part.get("id") or "")
        if part_id and part_id in self._seen_parts:
            return
        if part_id:
            self._seen_parts.add(part_id)
        tokens = part.get("tokens")
        if not isinstance(tokens, Mapping):
            return
        cache = tokens.get("cache")
        cache = cache if isinstance(cache, Mapping) else {}
        parts = _split_request(
            uncached=tokens.get("input"), read=cache.get("read"), write=cache.get("write")
        )
        if parts is None:
            return
        self.sources.add("opencode_step")
        output = _count(tokens.get("output"))
        reasoning = _count(tokens.get("reasoning"))
        if output is not None and reasoning is not None:
            output += reasoning
        self._record(_Request(*meta, *parts, output), subagent=False)

    def _compacted(self, compaction: _Compaction) -> None:
        self._compactions.append(compaction)
        if compaction.completed is not False:
            # The next request carries the summary, not what came before.
            self._running.compact()

    def _windows(self, value: Any) -> None:
        if not isinstance(value, Mapping):
            return
        for model, window in value.items():
            count = _count(window)
            if isinstance(model, str) and count:
                self.windows[model] = count

    def _lifecycle(
        self, payload: Mapping[str, Any], meta: tuple[int, int | None, str | None]
    ) -> None:
        phase = payload.get("phase")
        if phase == "started":
            self._platform_injections(payload.get("context_injections"), meta)
        elif phase == "context_injection":
            injection = payload.get("injection")
            injection = injection if isinstance(injection, Mapping) else {}
            self._event(
                meta,
                kind="injection",
                source=_label(injection.get("source"), 64) or "cli",
                label=_label(injection.get("label"), 200) or None,
                chars=_count(injection.get("chars")),
                tokens=self._estimate(payload),
            )
        elif phase == "context_prune":
            prune = payload.get("prune")
            prune = prune if isinstance(prune, Mapping) else {}
            self._event(
                meta,
                kind="prune",
                source=_label(prune.get("source"), 64) or "cli",
                label=_label(prune.get("tool"), 200) or None,
                call_id=_label(prune.get("call_id"), 256) or None,
                chars=_count(prune.get("chars")),
            )
        if phase == "init":
            model = payload.get("model")
            if isinstance(model, str) and model and self.main_model is None:
                self.main_model = model[:256]
            mode = payload.get("permission_mode")
            if isinstance(mode, str) and mode:
                self._event(meta, kind="mode", source="claude_init", mode=mode[:64])
            # Claude's start-up inventory (tool and MCP server names).
            self._snapshot(payload.get("snapshot"), meta)
        elif phase == "result":
            self._windows(payload.get("context_windows"))
        elif phase == "context_snapshot":
            self._snapshot(payload.get("snapshot"), meta)
        elif phase == "request_prefix":
            self._prefix(payload.get("prefix"), meta)
        elif phase == "compact_boundary":
            # Claude Code's own boundary, or pi's compaction, which says ``completed``.
            completed = payload.get("completed")
            self._compacted(
                _Compaction(
                    *meta,
                    source="cli_compact_boundary",
                    completed=completed if isinstance(completed, bool) else True,
                    **_report_fields(payload.get("compaction")),
                )
            )

    def _snapshot(self, report: Any, meta: tuple[int, int | None, str | None]) -> None:
        """Note a CLI context snapshot; its entries stay on the event."""
        if not isinstance(report, Mapping) or len(self._snapshots) >= MAX_ATTEMPT_SNAPSHOTS:
            return
        status = str(report.get("status") or "")
        window = _count(report.get("context_window")) or None
        self._snapshots.append(
            {
                "seq": meta[0],
                "event_id": meta[1],
                "at": meta[2],
                "source": str(report.get("source") or "")[:64],
                "status": status[:32],
                "total_tokens": _count(report.get("total_tokens")),
                "context_window": window,
            }
        )
        if status in {"ok", "partial"} and window:
            self._snapshot_window = window

    def _prefix(self, report: Any, meta: tuple[int, int | None, str | None]) -> None:
        """Note one prefix the request meter measured; its tools' names stay on the event."""
        if not isinstance(report, Mapping):
            return
        fingerprint = _label(report.get("fp"), 64)
        system, tools = report.get("system"), report.get("tools")
        system = system if isinstance(system, Mapping) else {}
        tools = tools if isinstance(tools, Mapping) else {}
        sizes = [
            _count(part.get(key)) for part in (system, tools) for key in ("chars", "ascii", "cjk")
        ]
        if not fingerprint or fingerprint in self._prefix_fingerprints or None in sizes:
            return
        self._prefix_fingerprints.add(fingerprint)
        self._prefixes_seen += 1
        if len(self._prefixes) >= MAX_ATTEMPT_PREFIXES:
            return
        counts = [value or 0 for value in sizes]
        self._prefixes.append(
            {
                "seq": meta[0],
                "event_id": meta[1],
                "at": meta[2],
                "fingerprint": fingerprint,
                "protocol": _label(report.get("protocol"), 32) or None,
                "mode": _label(report.get("mode"), 32) or None,
                "model": _label(report.get("model"), 256) or None,
                "system_chars": counts[0],
                "system_tokens": estimate_from_counts(
                    counts[1], counts[2], counts[0] - counts[1] - counts[2]
                ),
                "system_parts": _count(system.get("parts")) or 0,
                "tool_count": _count(tools.get("count")) or 0,
                "tool_chars": counts[3],
                "tool_tokens": estimate_from_counts(
                    counts[4], counts[5], counts[3] - counts[4] - counts[5]
                ),
            }
        )

    def _raw(self, payload: Mapping[str, Any], meta: tuple[int, int | None, str | None]) -> None:
        notification = payload.get("notification")
        if isinstance(notification, Mapping):
            self._codex(notification, meta, thread=payload.get("agent_thread_id"))
            return
        text = payload.get("raw_text")
        if isinstance(text, str):
            self._opencode(text, meta)

    def _codex(
        self,
        notification: Mapping[str, Any],
        meta: tuple[int, int | None, str | None],
        *,
        thread: Any,
    ) -> None:
        method = notification.get("method")
        params = notification.get("params")
        params = params if isinstance(params, Mapping) else {}
        if method == "thread/tokenUsage/updated":
            self._codex_report(params, meta, thread=thread)
            return
        if thread:
            return
        if method == "turn/started":
            started = params.get("turn")
            if isinstance(started, Mapping) and started.get("id"):
                self._codex_turn_started(str(started["id"]))
            return
        turn = str(params.get("turnId") or "")
        item = params.get("item")
        item = item if isinstance(item, Mapping) else {}
        if method == "item/completed" and item.get("type") == _CODEX_COMPACTION_ITEM:
            item_id = str(item.get("id") or "")
            if item_id and item_id in self._compaction_items:
                return
            self._compaction_items.add(item_id)
            if turn and turn in self._codex_compacted_turns:
                self._drop_codex_thread_compacted(turn)
            self._compacted(_Compaction(*meta, source="codex_context_compaction", turn_key=turn))
            return
        if method == "thread/compacted":
            if turn and any(
                c.turn_key == turn and c.source == "codex_context_compaction"
                for c in self._compactions
            ):
                return
            self._codex_compacted_turns.add(turn)
            self._compacted(_Compaction(*meta, source="codex_thread_compacted", turn_key=turn))

    def _drop_codex_thread_compacted(self, turn: str) -> None:
        self._compactions = [
            c
            for c in self._compactions
            if not (c.source == "codex_thread_compacted" and c.turn_key == turn)
        ]
        self._codex_compacted_turns.discard(turn)

    def _opencode(self, text: str, meta: tuple[int, int | None, str | None]) -> None:
        try:
            line = json.loads(text)
        except ValueError:
            # Clipped when stored: not an observation.
            self.unparsed_raw += 1
            return
        event = line.get("event") if isinstance(line, Mapping) else None
        if not isinstance(event, Mapping):
            return
        kind = event.get("type")
        properties = event.get("properties")
        properties = properties if isinstance(properties, Mapping) else {}
        part = properties.get("part")
        part = part if isinstance(part, Mapping) else {}
        if kind == "message.part.updated" and part.get("type") == "step-finish":
            self._opencode_step(part, meta)
        elif kind == "message.part.updated" and part.get("type") == "compaction":
            auto = part.get("auto")
            self._opencode_trigger = (
                ("auto" if auto else "manual") if isinstance(auto, bool) else None
            )
        elif kind == "session.compacted":
            self._compacted(
                _Compaction(
                    *meta, source="opencode_session_compacted", trigger=self._opencode_trigger
                )
            )
            self._opencode_trigger = None

    def _event(self, meta: tuple[int, int | None, str | None], **fields: Any) -> None:
        """Note one context event, bounded; the rest are counted."""
        self._events_seen += 1
        if len(self._events) < MAX_ATTEMPT_EVENTS:
            self._events.append(
                {
                    "seq": meta[0],
                    "event_id": meta[1],
                    "at": meta[2],
                    **{key: value for key, value in fields.items() if value is not None},
                }
            )

    def _platform_injections(self, value: Any, meta: tuple[int, int | None, str | None]) -> None:
        """What the platform wrapped this attempt's prompt in at claim (``started``)."""
        for item in value if isinstance(value, list) else []:
            if not isinstance(item, Mapping):
                continue
            listed = item.get("names")
            listed = listed if isinstance(listed, list) else []
            names = [name[:120] for name in listed if isinstance(name, str)]
            counts = [_count(item.get(key)) or 0 for key in ("ascii", "cjk")]
            chars = _count(item.get("chars"))
            self._event(
                meta,
                kind="injection",
                source="platform_" + _label(item.get("producer"), 32),
                items=_count(item.get("items")),
                names=names[:MAX_INJECTION_NAMES] or None,
                chars=chars,
                tokens=(
                    estimate_from_counts(counts[0], counts[1], (chars or 0) - sum(counts))
                    if chars is not None
                    else None
                ),
            )

    @staticmethod
    def _estimate(payload: Mapping[str, Any]) -> int | None:
        """The estimate for a lifecycle event's stored text, when it has one."""
        chars = _count(payload.get("text_chars"))
        if chars is None:
            return None
        ascii_chars, cjk = _count(payload.get("ascii")) or 0, _count(payload.get("cjk")) or 0
        return estimate_from_counts(ascii_chars, cjk, chars - ascii_chars - cjk)

    def _block(self, event_type: str, block_ms: Any) -> None:
        kind = _BLOCK_KIND.get(event_type)
        value = _count(block_ms)
        if kind is not None and value is not None:
            self._blocks[kind][0] += value
            self._blocks[kind][1] += 1

    def _add_content(
        self, category: ContentCategory, payload: Mapping[str, Any], *, chars_key: str = "chars"
    ) -> None:
        chars = _count(payload.get(chars_key))
        self._running.add(category, event_tokens(payload, chars_key=chars_key))
        if chars:
            known = self._content[category]
            known[0] += chars
            known[1] += _count(payload.get("ascii")) or 0
            known[2] += _count(payload.get("cjk")) or 0
            known[3] += 1
        if payload.get("truncated") is True:
            self.truncated = True

    def finish(self) -> dict[str, Any]:
        """The attempt's stored profile and its sortable summary columns."""
        window = self._main_window()
        requests = self._requests
        if self._streaming is not None and requests[-1] is self._streaming:
            # Its size may still come with the end of its answer.
            requests = requests[:-1]
        if window is not None:
            for request in requests:
                request.window = request.window or window
        kept, omitted = _bounded(requests)
        completed = [c for c in self._compactions if c.completed is not False]
        latest = requests[-1] if requests else None
        windows = [r.window for r in requests if r.window]
        compacted_after = bool(latest is not None and any(c.seq > latest.seq for c in completed))
        return {
            "v": CONTEXT_PROFILE_VERSION,
            "sources": sorted(self.sources),
            "main_model": self.main_model,
            "windows": dict(sorted(self.windows.items())),
            "requests": [request.point() for request in kept],
            "requests_omitted": omitted,
            "subagent_requests": self.subagent_requests,
            "subagent_peak": self.subagent_peak,
            "compactions": [c.record() for c in self._compactions[:MAX_ATTEMPT_COMPACTIONS]],
            "compactions_omitted": max(0, len(self._compactions) - MAX_ATTEMPT_COMPACTIONS),
            "content": {
                "basis": ESTIMATE_BASIS,
                "categories": {
                    category: {
                        "chars": chars,
                        "tokens": estimate_from_counts(ascii_chars, cjk, chars - ascii_chars - cjk),
                        "items": items,
                    }
                    for category, (chars, ascii_chars, cjk, items) in self._content.items()
                    if items
                },
                "truncated": self.truncated,
            },
            # What the next turn starts from.
            "content_tail": {
                "categories": dict(zip(POINT_CATEGORIES, self._running.local, strict=True)),
                "compacted": self._running.compacted,
            },
            "timing": self._timing_record(),
            "events": self._events,
            "events_omitted": max(0, self._events_seen - len(self._events)),
            "unparsed_raw": self.unparsed_raw,
            "snapshots": self._snapshots,
            "prefixes": self._prefixes,
            "prefixes_omitted": max(0, self._prefixes_seen - len(self._prefixes)),
            "summary": {
                "main_requests": len(requests),
                "subagent_requests": self.subagent_requests,
                "peak_prompt_tokens": _peak(r.prompt for r in requests),
                "latest_prompt_tokens": latest.prompt if latest else None,
                "latest_observed_at": latest.at if latest else None,
                "context_window": windows[-1] if windows else None,
                "compactions": len(completed),
                "compacted_after_latest": compacted_after,
            },
            # Summed over requests, each of which resends what the conversation
            # kept: per-request exposure, never the conversation's size.
            "totals": {
                "main": _totals(requests),
                "subagent": _totals(self._subagent_list),
            },
        }

    def _timing_record(self) -> dict[str, Any] | None:
        timing = self._timing.finish()
        if timing is not None:
            timing["blocks"] = {
                kind: {"ms": ms, "blocks": blocks}
                for kind, (ms, blocks) in self._blocks.items()
                if blocks
            }
        return timing

    def _main_window(self) -> int | None:
        """The window the conversation's own model ran under, when reported."""
        if self.main_model and self.main_model in self.windows:
            return self.windows[self.main_model]
        if len(self.windows) == 1:
            return next(iter(self.windows.values()))
        # A CLI snapshot's window (pi reports its model's) when nothing else did.
        return self._snapshot_window if not self.windows else None


def _peak(sizes: Iterable[int | None]) -> int | None:
    """The largest reported size, or None when none was."""
    return max((size for size in sizes if size is not None), default=None)


def _totals(requests: list[_Request]) -> dict[str, int]:
    """Every request's reported sizes summed; an unreported output is counted apart."""
    return {
        "requests": len(requests),
        "prompt_tokens": sum(r.prompt or 0 for r in requests),
        "cache_read_tokens": sum(r.cache_read or 0 for r in requests),
        "cache_write_tokens": sum(r.cache_write or 0 for r in requests),
        "output_tokens": sum(r.output or 0 for r in requests),
        "output_unreported": sum(1 for r in requests if r.output is None),
    }


def _bounded(requests: list[_Request]) -> tuple[list[_Request], int]:
    if len(requests) <= MAX_ATTEMPT_POINTS:
        return requests, 0
    half = MAX_ATTEMPT_POINTS // 2
    return [*requests[:half], *requests[-half:]], len(requests) - MAX_ATTEMPT_POINTS


def main_prefix(profile: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """The prefix of the conversation's own agent: the first that offers tools, else the first.

    Titles and summaries offer no tools, and a delegated agent's prefix comes later.
    """
    prefixes = [p for p in (profile or {}).get("prefixes") or [] if isinstance(p, Mapping)]
    return next((p for p in prefixes if p.get("tool_count")), prefixes[0] if prefixes else None)


def profile_is_current(profile: Any) -> bool:
    """Whether a stored profile was written by this reducer version."""
    return isinstance(profile, Mapping) and profile.get("v") == CONTEXT_PROFILE_VERSION
