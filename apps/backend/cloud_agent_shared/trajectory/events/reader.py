"""An attempt's events, read in order as records.

A reader keeps nothing that its spans do not say. Which call is open and which answer a block
belongs to is read from them, so another reader can go on after any event from the spans alone.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from cloud_agent_shared.runtime_catalog import runtime_definition
from cloud_agent_shared.storable_text import storable_text
from cloud_agent_shared.subscriptions import SIGN_IN_WAITING, SIGNED_IN
from cloud_agent_shared.text_tokens import estimate_from_counts
from cloud_agent_shared.trajectory.events.bridge_lines import bridge_event
from cloud_agent_shared.trajectory.events.codex_notifications import (
    BESIDE,
    LATEST,
    LOG,
    codex_event,
    holds_error,
    notification_of,
    words_of,
)
from cloud_agent_shared.trajectory.events.resources import TURN_STARTED, resource_records
from cloud_agent_shared.trajectory.facts import is_count, is_integer, is_name
from cloud_agent_shared.trajectory.records import (
    ATTEMPT,
    End,
    Grow,
    Note,
    Open,
    Window,
    known_time,
)
from cloud_agent_shared.trajectory.spans import Span, apply
from cloud_agent_shared.trajectory.stages import MAX_STAGES, STAGE_NAMES, STARTUP, STARTUP_FACTS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from cloud_agent_shared.trajectory.facts import Kind
    from cloud_agent_shared.trajectory.records import Clock, Ending, Record, State

#: The version of what a log and its sums are made with. Raise it when either says more or other
#: things of the same events: the worker then makes those of earlier turns again.
LOG_VERSION: Final = 4

logger = logging.getLogger(__name__)

#: The protocol of a ``raw`` event that is a piece of an answer.
_REPLY_PREVIEW: Final = "reply-preview"
#: Agents that speak ACP. They never say where one answer of the model ends.
_WITHOUT_ANSWERS: Final = frozenset({"antigravity", "grok", "muse"})
#: Agents whose whole texts are stored only once the turn is over, long after their answers.
_TEXTS_AT_THE_END: Final = frozenset({"kilo", "opencode"})
#: Codex runs calls one after another, each written by then, and counts tokens after the last.
_QUEUES_CALLS: Final = "codex"
#: Claude Code names each text by its answer's id and its place in it, ``msg_1:0``.
_NAMES_BLOCKS: Final = "claude-code"
#: Codex's call that starts a subagent, which returns while the agent works.
_RETURNS_AT_ONCE: Final = "spawn_agent"
#: The calls that start a subagent, for one that is told of before its call is named.
_STARTS_AN_AGENT: Final = frozenset({_RETURNS_AT_ONCE, "task"})
#: No block of an answer took a week to write.
_LONGEST_MS: Final = 7 * 24 * 3600 * 1000

#: Each token count and how runtimes spell it, in the order they are looked for.
_TOKENS: Final = {
    "input_tokens": ("input_tokens", "input_token_count", "prompt_tokens"),
    "output_tokens": ("output_tokens", "output_token_count", "completion_tokens"),
    "cache_read_tokens": ("cache_read_input_tokens", "cache_read_tokens", "cached_tokens"),
    "cache_write_tokens": ("cache_creation_input_tokens", "cache_write_tokens"),
    "reasoning_tokens": ("reasoning_output_tokens",),
}
#: The counts that add up to all the input of a model call, cached or not, by what its runtime
#: counts as input (``RuntimeDefinition.input_counts``). A provider without a cache leaves its
#: counts out.
_PROMPT: Final[Mapping[str | None, tuple[str, ...]]] = {
    None: (),
    "inclusive": ("input_tokens",),
    "disjoint": ("input_tokens", "cache_read_tokens", "cache_write_tokens"),
}
#: The payload keys that name another record's span. A reader needs the spans they name.
_NAMING: Final = (
    "id",
    "tool_use_id",
    "part_id",
    "parent_tool_use_id",
    "agent_thread_id",
    "usage_id",
)
_FACTS_OF_A_REQUEST: Final = (
    "protocol",
    "status_code",
    "first_byte_ms",
    "request_bytes",
    "response_bytes",
    "response_id",
    "provider_request_id",
)
#: Where a payload says something in words, in the order they are looked for.
_WORDS: Final = ("text", "content", "summary_text", "detail", "message")
#: Claude Code's tool that has a skill's text put into the conversation.
_SKILL: Final = "Skill"
#: What the tools that read or stop work in the background call the id of it.
_TASK_KEYS: Final = ("task_id", "shell_id", "bash_id")
#: The characters at the end of a result among which its exit code is looked for.
_LAST_WORDS: Final = 80
#: The phase of the owner's Stop: what is cut after it did not fail.
OWNER_STOPPED: Final = "cancelled_by_owner"
#: A phase that ends what another began.
_ENDS: Final = {
    "compact_boundary": "compaction_start",
    "compaction_aborted": "compaction_start",
    "workspace_ready": "workspace_preparing",
    SIGNED_IN: SIGN_IN_WAITING,
}
_ENDINGS: Final[dict[str, Ending]] = {
    "aborted": "stopped",
    "cancelled": "stopped",
    "interrupted": "stopped",
    "killed": "stopped",
    "stopped": "stopped",
    "error": "failed",
    "failed": "failed",
}


class Event(Protocol):
    """One thing that an adapter said of a turn, its texts masked."""

    @property
    def event_type(self) -> str:
        """Its kind, such as ``message``."""
        ...

    @property
    def payload(self) -> Mapping[str, Any] | None:
        """What it says."""
        ...

    @property
    def occurred_at(self) -> datetime | None:
        """When it happened, if that is known."""
        ...


def named_ids(events: Iterable[Event]) -> list[str]:
    """The runtime's ids that ``events`` name: a reader of them needs the spans that have one."""
    ids: dict[str, None] = {}
    for event in events:
        payload = event.payload or {}
        found = _stored_as_told(event.event_type, payload)
        for named in (payload, found[1] if found else {}):
            given = named.get("input")
            told = [named.get(key) for key in (*_NAMING, "task_id")]
            told += [given.get(key) for key in _TASK_KEYS] if isinstance(given, dict) else []
            ids.update((name, None) for name in told if is_name(name))
    # No span has an id that cannot be stored.
    return [name for name in ids if storable_text(name) == name]


class EventReader:
    """Reads one attempt's events, in order, as records.

    :attr:`records` are those of all the events read so far.
    """

    def __init__(self, runtime: str, spans: Iterable[Span] = (), *, last_no: int = 0) -> None:
        """Go on after ``last_no``, the highest number of a span so far.

        ``spans`` are those that matter to what follows: the attempt's own, the open ones with the
        spans they are part of, the parts of an open answer, the newest that the main agent said,
        did or was told, the owner's Stop, and those that have one of :func:`named_ids`.
        """
        self.records: list[Record] = []
        self._tells_answers = runtime not in _WITHOUT_ANSWERS
        self._tells_texts_late = runtime in _TEXTS_AT_THE_END
        self._queues_calls = runtime == _QUEUES_CALLS
        self._names_blocks = runtime == _NAMES_BLOCKS
        self._runtime = runtime
        definition = runtime_definition(runtime)
        self._exit_code_line = definition.exit_code_line if definition else None
        self._background = definition.background_commands if definition else None
        self._prompt = _PROMPT[definition.input_counts if definition else None]
        self._last_no = last_no
        self._at: datetime | None = None
        self._clock: Clock = "read"
        self._spans: dict[int, Span] = {}
        #: The spans that are open, in the order they opened.
        self._running: dict[int, Span] = {}
        #: The numbers of an answer's texts and calls.
        self._parts: dict[int, list[int]] = {}
        #: The newest span with an id, by the fact that holds it.
        self._named: dict[tuple[str, str], int] = {}
        #: The newest thing the main agent said, did or was told.
        self._newest: Span | None = None
        self._stopped = False
        for span in sorted(spans, key=lambda span: span.no):
            self._keep(span)

    def read(self, event: Event, *, clock: Clock = "read") -> None:
        """Add the records of ``event``, at least one. ``clock`` says what its time is."""
        self._at, self._clock = known_time(event.occurred_at), clock
        payload, before = event.payload or {}, len(self.records)
        self._read(event.event_type, payload)
        if len(self.records) == before:
            # It says nothing new. A line of it shows that the log lacks no event.
            self._add("runtime_log", f"{json.dumps([event.event_type, payload], sort_keys=True)}\n")

    def take(self) -> list[Record]:
        """The records so far, which the reader then no longer keeps."""
        taken, self.records = self.records, []
        return taken

    def read_or_keep(self, event: Event, *, clock: Clock = "read") -> None:
        """As :meth:`read`, but an event that cannot be read is kept as it came."""
        try:
            self.read(event, clock=clock)
        except Exception:
            logger.exception("An event of type %s cannot be read", event.event_type)
            said = {"event_type": event.event_type, "payload": event.payload}
            self._open("event", name="unread", state="failed", data=said)

    def report(self, resources: Mapping[str, Any]) -> None:
        """Add the records of the turn's resource report, which comes once, at the end."""
        told = [
            span
            for span in self._spans.values()
            if span.kind == "tool" or (span.kind == "event" and span.name == TURN_STARTED)
        ]
        for record in resource_records(resources, told, last_no=self._last_no):
            self._last_no = max(self._last_no, record.no)
            self._write(record)

    def _read(self, event_type: str, payload: Mapping[str, Any]) -> None:
        _READERS.get(event_type, EventReader._other)(self, event_type, payload)

    # ── what the model wrote ──────────────────────────────────────────────

    def _block(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """A whole text or reasoning, which its pieces may have come before."""
        kind: Kind = "thinking" if event_type == "thinking" else "text"
        agent = self._agent(payload)
        block_id = payload.get("preview_id") or payload.get("native_item_id")
        said = _Said(
            payload, "text", "usage", "preview_id", "native_item_id", "block_ms", "truncated"
        )
        facts = {"output_truncated": payload.get("truncated")}
        text = str(payload.get("text") or "")
        written = self._being_written(kind, block_id, agent)
        # Nothing else says that a turn is over that the owner stopped.
        stopped = self._tells_texts_late and self._stopped
        if written is None:
            told = payload.get("block_ms")
            length = min(told, _LONGEST_MS) if is_count(told) else None
            parent, message_id = self._answer(agent, payload), payload.get("usage_id")
            # An answer has its id. A message that the runtime wrote itself is of none.
            own = {"usage_id": message_id} if parent == ATTEMPT and message_id else {}
            self._open(
                kind,
                parent=parent,
                agent=agent,
                at=self._at and known_time(self._at - timedelta(milliseconds=length or 0)),
                state="stopped" if stopped else "done",
                duration_ms=length,
                output=text,
                facts={**facts, "block_id": block_id},
                data=said.else_ | own,
            )
        if stopped:
            self._break_off(agent, "stopped")
        if written is None:
            return
        answer = self._spans.get(written.parent)
        over = answer is not None and answer.state != "open"
        at = _end_of(answer) if answer is not None and over else self._at
        end = End(
            no=written.no,
            at=at,
            state=_ENDINGS.get(str(written.facts.get("status")), "done"),
            output=text,
            # Its pieces came over nearly this time. This is what the host measured.
            facts=_held({**facts, "written_ms": payload.get("block_ms")}),
            data=said.else_,
        )
        self._write(end)
        beside = self._being_written(kind, f"{block_id}{BESIDE}", agent)
        if beside is not None:
            self._write(End(no=beside.no, at=at))
        if not over:
            self._answer(agent, payload)

    def _piece(self, kind: Kind, piece: Mapping[str, Any]) -> None:
        """A piece of a text the model is writing."""
        agent, block_id = self._agent(piece), piece["native_item_id"]
        text, reset = str(piece.get("delta") or ""), piece.get("reset") is True
        block = self._being_written(kind, block_id, agent)
        named = {"usage_id": piece.get("usage_id")} if self._names_blocks else {}
        no = (
            block.no
            if block is not None
            else self._open(
                kind,
                parent=self._answer(agent, named),
                agent=agent,
                facts={"block_id": block_id, "summary": piece.get("summary")},
                data=_held({"agent_thread_id": piece.get("agent_thread_id")}),
            )
        )
        if text or reset:
            self._write(Grow(no=no, at=self._at, text=text, reset=reset))

    # ── answers ───────────────────────────────────────────────────────────

    def _answer(self, agent: int | None, payload: Mapping[str, Any]) -> int:
        """The answer that a block with ``payload`` is part of, opened if it is new.

        The attempt itself for a block that no answer is known of: one the runtime wrote itself,
        whose usage it says is none, or any block of a runtime that tells of no answers.
        """
        if not self._tells_answers or payload.get("usage", payload) is None:
            return ATTEMPT
        response_id = payload.get("usage_id")
        tokens = self._tokens(payload.get("usage"))
        facts = {"response_id": response_id, **tokens}
        known = self._having("response_id", response_id)
        current = known or self._current_answer(agent)
        if current is not None and (known is not None or _may_be_of(current, response_id, tokens)):
            self._learn(current, facts)
            return current.no
        if current is not None:
            self._end_untold(current)
        return self._open("answer", agent=agent, facts=facts)

    def _usage(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """What an answer cost, which is told as it ends, or the whole attempt."""
        if payload.get("usage_scope") == "attempt":
            return self._other(event_type, payload)
        agent = self._agent(payload)
        usage = payload.get("usage")
        tokens = self._tokens(usage if isinstance(usage, dict) else payload)
        response_id = payload.get("usage_id")
        named = ("model", "stop_reason", "context_window")
        facts = {
            "response_id": response_id,
            **{name: payload.get(name) for name in named},
            **tokens,
        }
        data = _Said(payload, "text", *named).else_
        known = self._having("response_id", response_id)
        answer = known or self._current_answer(agent)
        if answer is not None and known is None and not _may_be_of(answer, response_id, {}):
            self._end_untold(answer)
            answer = None
        state = self._ending(payload)
        if answer is None:
            # One that wrote nothing was cut, and what follows says why.
            cut = tokens.get("output_tokens") == 0 and not self._tells_texts_late
            self._open(
                "answer", agent=agent, state="open" if cut else state, facts=facts, data=data
            )
        elif answer.state != "open":
            self._learn(answer, facts)
            # Codex repeats its last count for an answer that it has no count of.
            current = self._current_answer(agent)
            if current is not None and "response_id" not in current.facts:
                self._end_answer(current, at=self._last_written(current))
        elif self._is_cut(answer, tokens):
            self._learn(answer, facts)
        else:
            news = _news(answer, facts)
            at = self._last_written(answer)
            self._end_answer(answer, at=at, state=state, facts=news, data=data)
        return None

    def _tokens(self, usage: object) -> dict[str, int]:
        """The counts ``usage`` has, by the names of their facts."""
        if not isinstance(usage, dict):
            return {}
        found = {
            fact: next((usage[name] for name in names if is_count(usage.get(name))), None)
            for fact, names in _TOKENS.items()
        }
        counts = {fact: count for fact, count in found.items() if count is not None}
        # No call has an empty input: 0 is a size that the provider did not tell.
        prompt = sum(counts.get(part, 0) for part in self._prompt)
        if prompt and "input_tokens" in counts:
            counts["prompt_tokens"] = prompt
        return counts

    def _learn(self, answer: Span, facts: Mapping[str, Any]) -> None:
        """Note what ``facts`` add: each block of an answer repeats those it began with."""
        news = _news(answer, facts)
        if news:
            self._write(Note(no=answer.no, facts=news))

    def _is_cut(self, answer: Span, tokens: Mapping[str, int]) -> bool:
        """Whether an answer counted nothing amid a text (pi). What follows says why it ended."""
        amid = any(part.state == "open" for part in self._texts(answer))
        return amid and not tokens.get("output_tokens") and not self._tells_texts_late

    def _last_written(self, answer: Span) -> datetime | None:
        """When the model had written ``answer``, of which something was just told.

        Codex, OpenCode and Kilo tell what an answer cost only once its calls are over. The model
        had written the last of them as it began, or before, if it waited for others to end.
        """
        parts = [self._spans[no] for no in self._parts.get(answer.no, ())]
        if all(part.kind != "tool" for part in parts):
            return self._at
        if not self._ends_in_a_call(answer):
            return _end_of(parts[-1]) or self._at
        calls = [part for part in parts if part.kind == "tool"]
        written = calls[-1].started_at
        if written is None:
            return self._at
        for call, next_ in pairwise(calls) if self._queues_calls else ():
            ended = _end_of(call)
            if ended and next_.started_at and ended <= next_.started_at:
                written -= timedelta(milliseconds=call.duration_ms or 0)
        return written

    def _ends_in_a_call(self, answer: Span) -> bool:
        parts = self._parts.get(answer.no, [])
        return any(self._spans[no].kind == "tool" for no in parts[-1:])

    def _end_answer(
        self,
        answer: Span,
        *,
        at: datetime | None,
        state: Ending = "done",
        facts: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
    ) -> None:
        """End an answer and the texts of it that are open.

        One that is told whole later only has noted that it was cut, if it was the last.
        """
        texts = [part for part in self._texts(answer) if part.state == "open"]
        if not self._tells_texts_late:
            for text in texts:
                self._write(End(no=text.no, at=at, state=state))
        elif state != "done" and texts and texts[-1].no == self._parts[answer.no][-1]:
            self._write(Note(no=texts[-1].no, at=self._at, facts={"status": state}))
        self._write(End(no=answer.no, at=at, state=state, facts=facts or {}, data=data or {}))

    def _end_untold(self, answer: Span) -> None:
        """End an answer whose own end was never told, only that another one began."""
        at = self._last_written(answer) if self._ends_in_a_call(answer) else None
        # A call alone says when its answer was over, not how long it took.
        known = at is not None and answer.started_at is not None and at > answer.started_at
        self._end_answer(answer, at=at if known else None)

    def _break_off(self, agent: int | None, state: Ending) -> None:
        """End the answer an agent was at when something cut it. One that made a call was whole."""
        answer = self._current_answer(agent)
        if answer is not None:
            whole = self._ends_in_a_call(answer)
            at = self._last_written(answer)
            self._end_answer(answer, at=at, state="done" if whole else state)

    # ── tools ─────────────────────────────────────────────────────────────

    def _tool_use(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """A call, which carries its own end when nothing else will tell of it."""
        del event_type
        agent = self._agent(payload)
        status = payload.get("native_tool_status")
        over = status is not None
        said = _Said(
            payload,
            "name",
            "id",
            "input",
            "usage",
            "mcp_server",
            "truncated",
            "is_error",
            "block_ms",
        )
        begun = self._open_call(payload.get("id"), agent) if over else None
        if begun is not None:
            self._end_call(begun, payload, output=payload.get("output"), data=said.less("output"))
            return
        state = self._ending(payload) if over else "open"
        self._open(
            "tool",
            name=payload.get("name"),
            parent=self._answer(agent, payload),
            agent=agent,
            state=state,
            input=payload.get("input"),
            output=payload.get("output") if over else None,
            facts={
                "call_id": payload.get("id"),
                "about_task": self._named_task(payload),
                "server": payload.get("mcp_server"),
                "status": status,
                "input_truncated": payload.get("truncated"),
                "written_ms": payload.get("block_ms"),
                "output_truncated": payload.get("truncated") if over else None,
            },
            data=said.less("output") | _error_of(state, payload) if over else said.else_,
        )

    def _tool_result(self, event_type: str, payload: Mapping[str, Any]) -> None:
        call = self._open_call(payload.get("tool_use_id"), self._agent(payload))
        if call is None:
            # No call, or two with one id: whose result this is cannot be known.
            return self._other(event_type, payload)
        said = _Said(payload, "tool_use_id", "is_error", "content", "exit_code", "truncated")
        content = payload.get("content")
        task_id = _started_task(payload)
        if task_id is not None:
            self._write(Grow(no=call.no, at=self._at, text=str(content or "")))
            returned = {
                "task_id": task_id,
                "returned_ms": self._since(call),
                "output_truncated": payload.get("truncated"),
            }
            self._write(Note(no=call.no, at=self._at, facts=_held(returned), data=said.else_))
            ended = call.facts.get("status")
            if ended is not None:
                # The work was over before the call returned.
                self._end_call(call, {"native_tool_status": ended}, output=None, data={})
            return None
        # Nothing at the end leaves what the call printed as it ran.
        self._end_call(call, payload, output=content or None, data=said.else_)
        self._end_named_task(call, payload)
        return None

    def _named_task(self, payload: Mapping[str, Any]) -> str | None:
        """The id of the work in the background that a call is to read or to stop."""
        tool, given = str(payload.get("name")).lower(), payload.get("input")
        tools = self._background
        if tools is None or tool not in (*tools.read_tools, *tools.stop_tools):
            return None
        named = (given.get(key) for key in _TASK_KEYS) if isinstance(given, dict) else ()
        return next(filter(is_name, named), None)

    def _end_named_task(self, call: Span, payload: Mapping[str, Any]) -> None:
        """End the work that ``call`` stopped, or read and found to be over."""
        tools, work = self._background, self._having("task_id", call.facts.get("about_task"))
        if tools is None or work is None or payload.get("is_error"):
            return
        ended: dict[str, Any] = {"native_tool_status": "stopped"}
        at: Literal["now"] | None = "now"
        if str(call.name).lower() not in tools.stop_tools:
            # That the work is over does not say since when.
            ended, at = _found_task(payload), None
            if ended["native_tool_status"] not in tools.ends:
                return
        if work.state == "open":
            self._end_call(work, ended, output=None, data={}, at=at)
        elif "exit_code" not in work.facts and is_integer(ended.get("exit_code")):
            self._write(Note(no=work.no, at=self._at, facts={"exit_code": ended["exit_code"]}))

    def _end_call(
        self,
        call: Span,
        payload: Mapping[str, Any],
        *,
        output: Any,
        data: Mapping[str, Any],
        at: datetime | Literal["now"] | None = "now",
    ) -> None:
        truncated = payload.get("truncated")
        if truncated is None and output is not None and call.facts.get("output_truncated"):
            # Only what it printed as it ran was cut, and this takes its place.
            truncated = False
        facts = {
            "status": payload.get("native_tool_status"),
            "exit_code": self._exit_code(payload),
            "output_truncated": truncated,
        }
        state = self._ending(payload)
        self._write(
            End(
                no=call.no,
                at=self._at if at == "now" else at,
                state=state,
                output=output,
                facts=_held(facts),
                data={**data, **_error_of(state, payload)},
            )
        )
        if call.name != _RETURNS_AT_ONCE:
            self._end_agent(call.no)

    def _exit_code(self, payload: Mapping[str, Any]) -> int | None:
        code, content = payload.get("exit_code"), payload.get("content")
        if is_integer(code):
            return code
        line = self._exit_code_line
        if line is None or payload.get("is_error") is not True or not isinstance(content, str):
            return None
        if line.at_end:
            said = re.search(line.pattern, content[-_LAST_WORDS:])
        else:
            said = re.match(line.pattern, content)
        return int(said[1]) if said else None

    def _end_agent(self, agent: int) -> None:
        """End the answer that a subagent was at when its call ended."""
        answer = self._current_answer(agent)
        if answer is not None:
            self._end_answer(answer, at=None)

    def _tool_output(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """What a call printed since the last time, or with ``reset`` all of it so far."""
        del event_type
        text, reset = str(payload.get("text") or ""), payload.get("reset") is True
        agent = self._agent(payload)
        call = self._open_call(payload.get("part_id"), agent) or self._open_call(
            payload.get("tool_use_id"), agent
        )
        if call is None:
            return self._add("runtime_log", f"{text}\n")
        self._write(Grow(no=call.no, at=self._at, text=text, reset=reset))
        if payload.get("truncated") and "output_truncated" not in call.facts:
            self._write(Note(no=call.no, at=self._at, facts={"output_truncated": True}))
        return None

    # ── the rest ──────────────────────────────────────────────────────────

    def _lifecycle(self, event_type: str, payload: Mapping[str, Any]) -> None:
        phase = str(payload.get("phase"))
        if phase in _ENDS:
            self._end_phase(event_type, payload)
        elif phase in _ENDS.values():
            self._other(event_type, payload, state="open")
        elif phase == "background_task_ended":
            self._background_end(event_type, payload)
        else:
            if phase == "api_retry" and not self._waits_for_an_agent():
                self._break_off(self._agent(payload), self._failed())
            elif phase == "result":
                self._end_turn(self._agent(payload), self._ending(payload))
            state = self._ending(payload) if phase == "result" else None
            injected = payload.get("context_injections") if phase == "started" else None
            self._other(event_type, payload, state=state)
            for each in injected if isinstance(injected, list) else ():
                self._platform_text(each)

    def _platform_text(self, told: Any) -> None:
        """One of the texts that the platform wrapped the prompt in, of which only the size is told."""
        if not isinstance(told, dict) or not is_name(told.get("producer")):
            return
        chars, *known = (told.get(name) for name in ("chars", "ascii", "cjk"))
        size = {}
        if is_count(chars):
            ascii_chars, cjk = (count if is_count(count) else 0 for count in known)
            estimate = estimate_from_counts(ascii_chars, cjk, chars - ascii_chars - cjk)
            size = {"output_chars": chars, "output_estimate": estimate}
        self._open(
            "event",
            name=f"platform_{told['producer']}",
            state="done",
            facts=size,
            data=_Said(told, "producer", "chars").else_,
        )

    def _end_phase(self, event_type: str, payload: Mapping[str, Any]) -> None:
        phase = payload["phase"]
        begun = next(
            (
                span
                for span in self._running.values()
                if span.kind == "event" and span.name == _ENDS[phase]
            ),
            None,
        )
        state: Ending = "done"
        if phase == "compaction_aborted":
            state = "failed" if payload.get("aborted") is False else "stopped"
        if begun is None:
            return self._other(event_type, payload, state=state)
        said = _Said(payload)
        self._write(
            End(no=begun.no, at=self._at, state=state, output=said.words(), data=said.else_)
        )
        return None

    def _background_end(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """The end of work that went on after its call returned."""
        call_id, task_id = payload.get("tool_use_id"), payload.get("task_id")
        call = self._open_call(call_id, self._agent(payload))
        said = _Said(payload, "phase", "tool_use_id")
        status = payload.get("status")
        # Some ends name the work alone.
        known = self._having("call_id", call_id) or self._having("task_id", task_id)
        if call is None and call_id is None and known is not None and known.state == "open":
            call = known
        if call is None:
            if known is not None:
                self._end_agent(known.no)
                if known.facts.get("task_id") == task_id:
                    # The agent stopped it, or read that it was over, which said not since when.
                    window = self._window_until_now(known) if known.duration_ms is None else None
                    self._write(Note(no=known.no, at=self._at, window=window, data=said.else_))
                    return None
            # Its call was made in an earlier turn.
            told_of = {"call_id": call_id, "task_id": task_id}
            return self._other(event_type, payload, state=self._ending(payload), facts=told_of)
        if "returned_ms" not in call.facts:
            # What the call returned is still to come, and ends it.
            ended = {"status": status or "completed"}
            self._write(Note(no=call.no, at=self._at, facts=_held(ended), data=said.else_))
            return None
        self._end_call(call, {"native_tool_status": status}, output=None, data=said.else_)
        return None

    def _waits_for_an_agent(self) -> bool:
        """Whether the open answer waits for a subagent, whose retry is not told apart from its own.

        Only OpenCode's and Kilo's answers stay open while their calls run.
        """
        return self._tells_texts_late and any(
            span.kind == "tool" and span.name in _STARTS_AN_AGENT for span in self._running.values()
        )

    def _end_turn(self, agent: int | None, state: Ending) -> None:
        """End what an agent was writing when its turn ended."""
        self._break_off(agent, state)
        for text in list(self._running.values()):
            if text.kind in ("text", "thinking") and text.agent == agent:
                parent = self._spans.get(text.parent)
                over = parent is not None and parent.state != "open"
                at = _end_of(parent) if parent is not None and over else self._at
                self._write(End(no=text.no, at=at, state=state))

    def _error(self, event_type: str, payload: Mapping[str, Any]) -> None:
        # The runner's count of failed calls ends nothing.
        if "first" not in payload:
            self._break_off(self._agent(payload), self._failed())
        self._other(event_type, payload, state=self._failed())

    def _request(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """A request to a model's provider, which is told of as it ends.

        It says nothing of the answers that are being written: it may be another's. Its answer is
        the one with the same ``response_id``, if the runtime tells that.
        """
        del event_type
        told = payload.get("duration_ms")
        length = min(told, _LONGEST_MS) if is_count(told) else None
        facts = {name: payload.get(name) for name in _FACTS_OF_A_REQUEST}
        state = self._ending({"status": payload.get("outcome")})
        failed = {"is_error": payload.get("outcome") == "failed"}
        self._open(
            "request",
            name=payload.get("model"),
            at=self._at and known_time(self._at - timedelta(milliseconds=length or 0)),
            state=state,
            duration_ms=length,
            facts=facts,
            data=_Said(payload, "model", "outcome", "duration_ms", *facts).else_
            | _error_of(state, failed),
        )

    # ── the startup ───────────────────────────────────────────────────────

    def _stage(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """What ran inside a stage of the turn's startup, that it ended, and what began then."""
        del event_type
        told, held = payload.get("stages"), payload.get("facts")
        self._stages_within(payload.get("within"), told if isinstance(told, list) else [])
        ended = self._open_stage(payload.get("ended"))
        if ended is not None:
            state = self._ending({"status": payload.get("state")})
            self._end_stage(ended, state, held if isinstance(held, dict) else {})
        if is_name(payload.get("began")):
            self._open_a_stage(payload["began"], parent=self._startup())

    def _end_stage(self, ended: Span, state: Ending, facts: Mapping[str, Any]) -> None:
        """End a stage. What is still under way as the startup ends, ends with it."""
        under_way = [span for span in self._running.values() if span.kind == "stage"]
        for span in reversed(under_way) if ended.name == STARTUP else ():
            if span.no != ended.no:
                self._write(End(no=span.no, at=self._at, state=state))
        known = _held({name: facts.get(name) for name in STARTUP_FACTS})
        self._write(End(no=ended.no, at=self._at, state=state, facts=known))

    def _stages_within(self, name: object, told: list[Any]) -> None:
        """Those that were timed on their own, each after the one it was inside."""
        around = self._open_stage(name)
        outer = around.no if around is not None else self._startup()
        #: By its place in ``told``.
        numbers: dict[int, int] = {}
        for place, stage in enumerate(told[:MAX_STAGES]):
            if not isinstance(stage, dict):
                continue
            began, length = _moment(stage.get("started_at")), stage.get("duration_ms")
            if not is_name(stage.get("name")) or began is None or not is_count(length):
                continue
            inside = stage.get("within")
            numbers[place] = self._open_a_stage(
                stage["name"],
                at=began,
                parent=numbers.get(inside, outer) if is_count(inside) else outer,
                state=self._failed() if stage.get("state") == "failed" else "done",
                duration_ms=min(length, _LONGEST_MS),
            )

    def _open_a_stage(self, name: str, **fields: Any) -> int:
        """Open a stage. A name that is not known, of a newer host, is only noted beside it."""
        if name in STAGE_NAMES:
            return self._open("stage", name=name, **fields)
        return self._open("stage", data={"name": name}, **fields)

    def _open_stage(self, name: object) -> Span | None:
        """The open stage that ``name`` says, which has none if the name is not known."""
        if not is_name(name):
            return None
        known = name if name in STAGE_NAMES else None
        for span in reversed(self._running.values()):
            if span.kind == "stage" and span.name == known:
                return span
        return None

    def _startup(self) -> int:
        startup = self._open_stage(STARTUP)
        return startup.no if startup is not None else ATTEMPT

    def _message(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """A message the owner sent into the turn."""
        del event_type
        said = _Said(payload, "text")
        self._open("message", state="done", input=payload.get("text"), data=said.else_)

    def _raw(self, event_type: str, payload: Mapping[str, Any]) -> None:
        found = _stored_as_told(event_type, payload, self._runtime)
        if found is None:
            return self._other(event_type, payload)
        name, read = found
        if name == LOG:
            return self._add("runtime_log", f"{read['text']}\n")
        if name == LATEST:
            return self._add(read["name"], read["text"], agent=self._agent(read), reset=True)
        if name in ("message", "thinking") and "delta" in read:
            return self._piece("thinking" if name == "thinking" else "text", read)
        return self._read(name, read)

    def _other(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        state: Ending | Literal["open"] | None = None,
        facts: Mapping[str, Any] | None = None,
    ) -> None:
        """Anything without a kind of its own: an event with all that it said."""
        agent = self._agent(payload)
        usage = payload.get("usage")
        tokens = self._tokens(usage)
        if payload.get("usage_scope") == "attempt" and agent is None and tokens:
            attempt = self._spans.get(ATTEMPT)
            total = attempt.facts if attempt is not None else {}
            summed = {name: total.get(name, 0) + count for name, count in tokens.items()}
            covered = {"counted_through": self._last_no}
            self._write(Note(no=ATTEMPT, at=self._at, facts=summed | covered))
            tokens = {}
        name = payload.get("phase") if event_type == "lifecycle" else event_type
        placed = ("phase", "context_injections") if event_type == "lifecycle" else ()
        said = _Said(payload, "truncated", *placed)
        output = None if state == "open" else said.words()
        notification = notification_of(payload)
        if notification is not None:
            # Its text is only its method.
            name, output = notification["method"], words_of(notification)
        failed = holds_error(payload) or payload.get("is_error") is True
        if agent is None:
            self._learn_of_the_model(payload)
        self._open(
            "event",
            name=name if is_name(name) else event_type,
            parent=self._skill_that_said(payload) if agent is None else ATTEMPT,
            agent=agent,
            state=state or ("failed" if failed else "done"),
            output=output,
            facts={**tokens, **(facts or {}), "output_truncated": payload.get("truncated")},
            data=said.else_,
        )

    def _learn_of_the_model(self, payload: Mapping[str, Any]) -> None:
        """Keep on the attempt what a runtime tells only once of its model: its name and window."""
        attempt = self._spans.get(ATTEMPT)
        known = attempt.facts if attempt is not None else {}
        facts: dict[str, Any] = {}
        windows, snapshot = payload.get("context_windows"), payload.get("snapshot")
        if payload.get("phase") == "init" and "model" not in known:
            facts["model"] = payload.get("model")
        if isinstance(windows, dict) and windows:
            # Of several models, only the attempt's own counts.
            [only, *others] = windows.values()
            facts["context_window"] = windows.get(known.get("model"), None if others else only)
        elif isinstance(snapshot, dict) and "context_window" not in known:
            facts["context_window"] = snapshot.get("context_window")
        if news := _held(facts):
            self._write(Note(no=ATTEMPT, at=self._at, facts=news))

    def _skill_that_said(self, payload: Mapping[str, Any]) -> int:
        """The call of the skill whose text the runtime put into the conversation, if one did."""
        newest = self._newest
        if payload.get("phase") != "context_injection" or newest is None:
            return ATTEMPT
        return newest.no if newest.kind == "tool" and newest.name == _SKILL else ATTEMPT

    def _add(self, name: str, text: str, *, agent: int | None = None, reset: bool = False) -> None:
        """Add to a text that goes on through the attempt, or with ``reset`` replace it."""
        going = (
            span.no
            for span in self._running.values()
            if span.kind == "event" and span.name == name and span.agent == agent
        )
        no = next(going, None) or self._open("event", name=name, agent=agent)
        self._write(Grow(no=no, at=self._at, text=text, reset=reset))

    def _ending(self, payload: Mapping[str, Any]) -> Ending:
        """How a call or a turn ended, by its own word for it or else by whether it is an error."""
        status = payload.get("native_tool_status") or payload.get("status")
        if status == "skipped":
            # A call with nothing to change is told as an error, and is none.
            return "done"
        state = _ENDINGS.get(str(status), "failed" if payload.get("is_error") else "done")
        return self._failed() if state == "failed" else state

    def _failed(self) -> Ending:
        """The state of what failed: the owner's Stop reads as a failure to the runtime."""
        return "stopped" if self._stopped else "failed"

    # ── spans ─────────────────────────────────────────────────────────────

    def _agent(self, payload: Mapping[str, Any]) -> int | None:
        """The call whose subagent ``payload`` is of. None: the main agent."""
        call_id, thread = payload.get("parent_tool_use_id"), payload.get("agent_thread_id")
        name = call_id if is_name(call_id) else thread
        if not is_name(name):
            return None
        # One that was told of before its call was named keeps the span it got then.
        known = self._having("call_id", thread) or self._having("call_id", name)
        if known is not None:
            return known.no
        if name == thread:
            starting = [
                span.no
                for span in self._running.values()
                if span.kind == "tool" and span.name in _STARTS_AN_AGENT
            ]
            if len(starting) == 1:
                return starting[0]
        # A subagent whose call is not known is still not the main agent.
        return self._open("event", name="agent", state="done", facts={"call_id": name})

    def _having(self, fact: str, value: object) -> Span | None:
        """The newest span with an id."""
        no = self._named.get((fact, value)) if isinstance(value, str) else None
        return self._spans[no] if no is not None else None

    def _current_answer(self, agent: int | None) -> Span | None:
        """The answer that an agent is writing."""
        for span in reversed(self._running.values()):
            if span.kind == "answer" and span.agent == agent:
                return span
        return None

    def _being_written(self, kind: Kind, block_id: object, agent: int | None) -> Span | None:
        """The open text with a runtime's id, which some use again for a later one."""
        for span in self._running.values() if is_name(block_id) else ():
            same = span.kind == kind and span.agent == agent
            if same and span.facts.get("block_id") == block_id:
                return span
        return None

    def _open_call(self, call_id: object, agent: int | None) -> Span | None:
        """The open call with an id, if there is exactly one."""
        if not is_name(call_id):
            return None
        calls = [
            span
            for span in self._running.values()
            if span.kind == "tool" and span.facts.get("call_id") == call_id
        ]
        if len(calls) > 1:
            calls = [span for span in calls if span.agent == agent]
        return calls[0] if len(calls) == 1 else None

    def _texts(self, answer: Span) -> list[Span]:
        parts = (self._spans[no] for no in self._parts.get(answer.no, ()))
        return [part for part in parts if part.kind != "tool"]

    def _open(self, kind: Kind, *, at: datetime | None = None, **fields: Any) -> int:
        """Open a span and return its number. Without a parent, a subagent's call caused it."""
        self._last_no += 1
        name = fields.pop("name", None)
        self._write(
            Open(
                no=self._last_no,
                kind=kind,
                at=at or self._at,
                clock=self._clock,
                name=name if is_name(name) else None,
                parent=fields.pop("parent", ATTEMPT) or fields.get("agent") or ATTEMPT,
                facts=_held(fields.pop("facts", {})),
                **fields,
            )
        )
        return self._last_no

    def _write(self, record: Record) -> None:
        self.records.append(record)
        if not isinstance(record, Grow):
            # Where in the log the record will stand is not known here, and matters to no reading.
            self._keep(apply(self._spans.get(record.no), record, 1))

    def _keep(self, span: Span) -> None:
        new = span.no not in self._spans
        self._spans[span.no] = span
        if span.state == "open":
            self._running[span.no] = span
        else:
            self._running.pop(span.no, None)
        for fact in ("call_id", "response_id", "task_id"):
            # A request has the id of its answer too, and is not the answer. The end of work that an
            # earlier turn left is not the work.
            if fact in span.facts and span.kind != ("event" if fact == "task_id" else "request"):
                key = fact, span.facts[fact]
                self._named[key] = max(span.no, self._named.get(key, 0))
        if new and span.kind in ("text", "thinking", "tool", "message"):
            if span.parent != ATTEMPT:
                self._parts.setdefault(span.parent, []).append(span.no)
            if span.agent is None:
                self._newest = span
        self._stopped = self._stopped or (span.kind == "event" and span.name == OWNER_STOPPED)

    def _since(self, span: Span) -> int | None:
        """How long ago the span started: 0 if the clock was set back since."""
        if self._at is None or span.started_at is None:
            return None
        return max(0, int((self._at - span.started_at) / timedelta(milliseconds=1)))

    def _window_until_now(self, span: Span) -> Window | None:
        """The time since the span started, unless the host did not say when either was."""
        length = self._since(span)
        if span.started_at is None or length is None or self._clock != "read":
            return None
        return Window(started_at=span.started_at, duration_ms=length, clock="read")


class _Said:
    """What a payload says beside the fields a record has a place for."""

    def __init__(self, payload: Mapping[str, Any], *placed: str) -> None:
        gone = {*placed, "usage_id", "parent_tool_use_id"}
        self.else_ = {
            name: held for name, held in payload.items() if name not in gone and held is not None
        }

    def less(self, *names: str) -> dict[str, Any]:
        return {name: held for name, held in self.else_.items() if name not in names}

    def words(self) -> Any:
        """Take out what it says in words, if it says anything so."""
        name = next((name for name in _WORDS if self.else_.get(name)), None)
        return self.else_.pop(name) if name is not None else None


def _stored_as_told(
    event_type: str, payload: Mapping[str, Any], runtime: str | None = None
) -> tuple[str, dict[str, Any]] | None:
    """What a line of the runtime that was stored as it came says in the words of other events.

    A line of another runtime than ``runtime`` says nothing. None: whichever this is of.
    """
    if event_type != "raw":
        return None
    preview_id = payload.get("preview_id")
    if payload.get("protocol") == _REPLY_PREVIEW and is_name(preview_id):
        answer = {"usage_id": preview_id.rpartition(":")[0] or None}
        said = {"native_item_id": preview_id, "delta": payload.get("delta")}
        return "message", {**payload, **answer, **said}
    if runtime in (None, _QUEUES_CALLS) and (found := codex_event(payload)):
        return found
    return bridge_event(payload) if runtime is None or runtime in _TEXTS_AT_THE_END else None


def _moment(told: object) -> datetime | None:
    try:
        return known_time(datetime.fromisoformat(told)) if isinstance(told, str) else None
    except ValueError:
        return None


def _held(facts: Mapping[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in facts.items() if value is not None}


def _error_of(state: State, payload: Mapping[str, Any]) -> dict[str, Any]:
    """That a call or a request failed, where it was stopped and its state does not say so."""
    return {"is_error": True} if state == "stopped" and payload.get("is_error") else {}


def _news(answer: Span, facts: Mapping[str, Any]) -> dict[str, Any]:
    """What ``facts`` say of an answer that is not known: something new, or a higher count."""
    known = answer.facts
    return {
        name: value
        for name, value in _held(facts).items()
        if name not in known or (name.endswith("_tokens") and value > known[name])
    }


def _may_be_of(answer: Span, response_id: object, tokens: Mapping[str, int]) -> bool:
    """Whether a block with these may belong to the answer that is being written.

    Older hosts gave no ids. The blocks of one answer then have the same counts.
    """
    if is_name(response_id):
        return "response_id" not in answer.facts
    return all(answer.facts.get(name, count) == count for name, count in tokens.items())


def _end_of(span: Span | None) -> datetime | None:
    if span is None or span.started_at is None or span.duration_ms is None:
        return None
    return span.started_at + timedelta(milliseconds=span.duration_ms)


def _started_task(payload: Mapping[str, Any]) -> str | None:
    """The id of the work in the background, if a result only says that its call goes on there.

    Claude Code alone tells of that.
    """
    told = payload.get("structured_output")
    if not isinstance(told, dict) or payload.get("is_error"):
        return None
    started = told.get("backgroundTaskId")
    if not is_name(started) and told.get("status") == "async_launched":
        started = told.get("agentId")
    return started if is_name(started) else None


def _found_task(payload: Mapping[str, Any]) -> dict[str, Any]:
    """How a call found the work that it read, in Claude Code's words now or in earlier ones."""
    told = payload.get("structured_output")
    found = told if isinstance(told, dict) else {}
    if isinstance(found.get("task"), dict):
        found = found["task"]
    return {"native_tool_status": found.get("status"), "exit_code": found.get("exitCode")}


_READERS: Final[dict[str, Callable[[EventReader, str, Mapping[str, Any]], None]]] = {
    "message": EventReader._block,
    "thinking": EventReader._block,
    "usage": EventReader._usage,
    "tool_use": EventReader._tool_use,
    "tool_result": EventReader._tool_result,
    "tool_output": EventReader._tool_output,
    "lifecycle": EventReader._lifecycle,
    "error": EventReader._error,
    "user_message": EventReader._message,
    "model_request": EventReader._request,
    "stage": EventReader._stage,
    "raw": EventReader._raw,
}
