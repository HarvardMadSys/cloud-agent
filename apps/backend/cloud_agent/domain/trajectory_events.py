"""The records that an attempt's stored events stand for.

For turns whose host still sends events, and for those from before there were records. It goes when
the events go.

A reader keeps nothing of its own between two batches. Which call is open and which answer a block
belongs to is read from the spans the log already adds up to, so it can go on from any batch.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final

from cloud_agent.domain.codex_notifications import BESIDE, LOG, codex_event, holds_error
from cloud_agent_shared.subscriptions import SIGN_IN_WAITING, SIGNED_IN
from cloud_agent_shared.trajectory.facts import is_count, is_integer, is_name
from cloud_agent_shared.trajectory.records import ATTEMPT, End, Grow, Note, Open
from cloud_agent_shared.trajectory.spans import Span, apply

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from datetime import datetime

    from cloud_agent.domain.execution import ReportedEvent
    from cloud_agent_shared.trajectory.facts import Kind
    from cloud_agent_shared.trajectory.records import Clock, Ending, Record

#: The protocol of a ``raw`` event that is a piece of an answer.
_REPLY_PREVIEW: Final = "reply-preview"
#: Agents that speak ACP. They never say where one answer of the model ends.
_WITHOUT_ANSWERS: Final = frozenset({"antigravity", "grok", "muse"})

#: Each token count and how runtimes spell it, in the order they are looked for.
_TOKENS: Final = {
    "input_tokens": ("input_tokens", "input_token_count", "prompt_tokens"),
    "output_tokens": ("output_tokens", "output_token_count", "completion_tokens"),
    "cache_read_tokens": ("cache_read_input_tokens", "cache_read_tokens", "cached_tokens"),
    "cache_write_tokens": ("cache_creation_input_tokens", "cache_write_tokens"),
    "reasoning_tokens": ("reasoning_output_tokens",),
}
#: The payload keys that name another record's span. A reader needs the spans they name.
_NAMING: Final = ("id", "tool_use_id", "parent_tool_use_id", "agent_thread_id", "usage_id")
#: A phase that ends what another began.
_ENDS: Final = {
    "compact_boundary": "compaction_start",
    "compaction_aborted": "compaction_start",
    "workspace_ready": "workspace_preparing",
    SIGNED_IN: SIGN_IN_WAITING,
}
_ENDINGS: Final[dict[str, Ending]] = {
    "cancelled": "stopped",
    "stopped": "stopped",
    "killed": "stopped",
    "failed": "failed",
    "error": "failed",
}


def named_ids(events: Iterable[ReportedEvent]) -> list[str]:
    """The runtime's ids that ``events`` name: a reader of them needs the spans that have one."""
    ids: dict[str, None] = {}
    for event in events:
        payload = event.payload or {}
        found = codex_event(payload)
        for named in (payload, found[1] if found else {}):
            ids.update((named[key], None) for key in _NAMING if is_name(named.get(key)))
    return list(ids)


class EventReader:
    """Reads one attempt's events, in order, as records."""

    def __init__(self, runtime: str, spans: Iterable[Span] = (), *, last_no: int = 0) -> None:
        """Go on after ``last_no``, the highest number of a span so far.

        ``spans`` are those that matter to what follows: the attempt's own, the open ones, and
        those that have one of :func:`named_ids`.
        """
        self._has_answers = runtime not in _WITHOUT_ANSWERS
        self._spans = {span.no: span for span in spans}
        self._last_no = last_no
        self._at: datetime | None = None
        self._clock: Clock = "read"
        self._records: list[Record] = []

    def read(self, event: ReportedEvent, *, clock: Clock = "read") -> list[Record]:
        """The records of ``event``. ``clock`` says what its time is."""
        self._at, self._clock, self._records = event.occurred_at, clock, []
        self._read(event.event_type, event.payload or {})
        return self._records

    def _read(self, event_type: str, payload: Mapping[str, Any]) -> None:
        _READERS.get(event_type, EventReader._other)(self, event_type, payload)

    # ── what the model wrote ──────────────────────────────────────────────

    def _block(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """A whole text or reasoning, which its pieces may have come before."""
        agent = self._agent(payload)
        block_id = payload.get("preview_id") or payload.get("native_item_id")
        said = _Said(
            payload, "text", "usage", "preview_id", "native_item_id", "block_ms", "truncated"
        )
        facts = {"output_truncated": payload.get("truncated")}
        kind: Kind = "thinking" if event_type == "thinking" else "text"
        answer = self._answer(agent, payload)
        written = self._find(kind, "block_id", block_id, agent=agent)
        text = str(payload.get("text") or "")
        if written is not None and written.state == "open":
            # A text can be told whole only once its turn is over, when its end is long past.
            over = written.parent != ATTEMPT and self._spans[written.parent].state != "open"
            at = None if over else self._at
            self._write(End(no=written.no, at=at, output=text, facts=facts, data=said.else_))
            beside = self._find(kind, "block_id", f"{block_id}{BESIDE}", agent=agent)
            if beside is not None and beside.state == "open":
                self._write(End(no=beside.no, at=at))
            return
        length = payload.get("block_ms") if is_count(payload.get("block_ms")) else None
        self._open(
            kind,
            parent=answer,
            agent=agent,
            at=self._before(length),
            state="done",
            duration_ms=length,
            output=text,
            facts={**facts, "block_id": block_id},
            data=said.else_,
        )

    def _piece(self, kind: Kind, piece: Mapping[str, Any]) -> None:
        """A piece of a text the model is writing."""
        agent, block_id = self._agent(piece), piece["native_item_id"]
        text, reset = str(piece.get("delta") or ""), piece.get("reset") is True
        block = self._find(kind, "block_id", block_id, agent=agent)
        if block is not None and block.state != "open":
            return self._log(f"{kind} {block_id} after its end: {text}")
        no = (
            block.no
            if block
            else self._open(
                kind,
                parent=self._answer(agent, {}),
                agent=agent,
                facts={"block_id": block_id, "summary": piece.get("summary")},
            )
        )
        if text or reset:
            self._write(Grow(no=no, at=self._at, text=text, reset=reset))
        return None

    # ── answers ───────────────────────────────────────────────────────────

    def _answer(self, agent: int | None, payload: Mapping[str, Any]) -> int:
        """The answer that a block with ``payload`` is part of, opened if it is new.

        The attempt itself for a block that no answer is known of: one the runtime wrote itself,
        whose usage it says is none, or any block of a runtime that tells of no answers.
        """
        if not self._has_answers or payload.get("usage", payload) is None:
            return ATTEMPT
        response_id = payload.get("usage_id")
        known = self._find("answer", "response_id", response_id, agent=agent)
        tokens = _tokens(payload.get("usage"))
        if known is not None:
            self._raise(known, tokens)
            return known.no
        current = self._find("answer", agent=agent)
        if current is not None:
            if not is_name(response_id):
                return current.no
            if "response_id" not in current.facts:
                self._write(Note(no=current.no, facts={"response_id": response_id, **tokens}))
                return current.no
            # Its own end was never told, only that another one began.
            self._write(End(no=current.no))
        return self._open("answer", agent=agent, facts={"response_id": response_id, **tokens})

    def _raise(self, answer: Span, tokens: Mapping[str, int]) -> None:
        """Note the counts that grew: each block of an answer repeats those it began with."""
        grown = _grown(answer, tokens)
        if grown:
            self._write(Note(no=answer.no, facts=grown))

    def _usage(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """What an answer cost, which is told as it ends, or the whole attempt."""
        if payload.get("usage_scope") == "attempt":
            return self._other(event_type, payload)
        agent = self._agent(payload)
        usage = payload.get("usage")
        tokens = _tokens(usage if isinstance(usage, dict) else payload)
        response_id = payload.get("usage_id")
        facts = {"response_id": response_id, "model": payload.get("model")}
        answer = self._find("answer", "response_id", response_id, agent=agent)
        if answer is None:
            answer = self._find("answer", agent=agent)
            if answer is not None and is_name(response_id) and "response_id" in answer.facts:
                self._write(End(no=answer.no))
                answer = None
        said = _Said(payload, "model", "text")
        if answer is None:
            self._open(
                "answer",
                agent=agent,
                state="done",
                at=self._at,
                facts={**facts, **tokens},
                data=said.else_,
            )
        elif answer.state == "open":
            grown = {**facts, **_grown(answer, tokens)}
            self._write(End(no=answer.no, at=self._at, facts=grown, data=said.else_))
        else:
            self._raise(answer, tokens)
        return None

    # ── tools ─────────────────────────────────────────────────────────────

    def _tool_use(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """A call, which carries its own end when nothing else will tell of it."""
        del event_type
        agent = self._agent(payload)
        said = _Said(payload, "name", "id", "input", "usage", "mcp_server", "truncated", "is_error")
        status = payload.get("native_tool_status")
        over = status is not None
        failed = payload.get("is_error") is True
        self._open(
            "tool",
            name=payload.get("name"),
            parent=self._answer(agent, payload),
            agent=agent,
            state=("failed" if failed else _ENDINGS.get(str(status), "done")) if over else "open",
            input=payload.get("input"),
            output=payload.get("output") if over else None,
            facts={
                "call_id": payload.get("id"),
                "server": payload.get("mcp_server"),
                "status": status,
                "input_truncated": payload.get("truncated"),
            },
            data=said.less("output") if over else said.else_,
        )

    def _tool_result(self, event_type: str, payload: Mapping[str, Any]) -> None:
        call_id = payload.get("tool_use_id")
        agent = self._agent(payload)
        calls = [
            span
            for span in self._having("tool", "call_id", call_id)
            if span.state == "open" and agent in (None, span.agent)
        ]
        if len(calls) != 1:
            # No call, or two with one id: whose result this is cannot be known.
            return self._other(event_type, payload)
        call = calls[0]
        said = _Said(payload, "tool_use_id", "is_error", "content", "exit_code", "truncated")
        status = payload.get("native_tool_status")
        facts = {
            "status": status,
            "exit_code": payload.get("exit_code") if is_integer(payload.get("exit_code")) else None,
            "output_truncated": payload.get("truncated"),
        }
        if _goes_on(payload):
            self._write(Grow(no=call.no, at=self._at, text=str(payload.get("content") or "")))
            facts["returned_ms"] = self._since(call)
            self._write(Note(no=call.no, at=self._at, facts=facts, data=said.else_))
            return None
        state: Ending = "failed" if payload.get("is_error") else "done"
        self._end_tool(
            call,
            End(
                no=call.no,
                at=self._at,
                # A call with nothing to change is told as an error, and is none.
                state="done" if status == "skipped" else _ENDINGS.get(str(status), state),
                output=payload.get("content"),
                facts=facts,
                data=said.else_,
            ),
        )
        return None

    def _tool_output(self, event_type: str, payload: Mapping[str, Any]) -> None:
        call = self._find("tool", "call_id", payload.get("tool_use_id"))
        if call is None or call.state != "open":
            return self._other(event_type, payload)
        self._write(Grow(no=call.no, at=self._at, text=str(payload.get("text") or "")))
        return None

    def _end_tool(self, call: Span, end: End) -> None:
        """End a call and, if it was a subagent's, the answer that subagent was at."""
        self._write(end)
        for span in list(self._spans.values()):
            if span.agent == call.no and span.kind == "answer" and span.state == "open":
                self._write(End(no=span.no))

    # ── the rest ──────────────────────────────────────────────────────────

    def _lifecycle(self, event_type: str, payload: Mapping[str, Any]) -> None:
        phase = payload.get("phase")
        said = _Said(payload, "phase", "text")
        begun = self._find("event", name=_ENDS.get(str(phase)))
        if begun is not None:
            state: Ending = "stopped" if phase == "compaction_aborted" else "done"
            data = {"phase": phase, **said.else_}
            self._write(End(no=begun.no, at=self._at, state=state, data=data))
        elif phase in _ENDS.values():
            self._open("event", name=phase, data=said.else_)
        elif phase == "background_task_ended":
            self._background_end(event_type, payload)
        else:
            if phase in ("api_retry", "result"):
                self._end_answer(payload, "failed" if phase == "api_retry" else "done")
            self._other(event_type, payload)

    def _background_end(self, event_type: str, payload: Mapping[str, Any]) -> None:
        call = self._find("tool", "call_id", payload.get("tool_use_id"))
        if call is None or call.state != "open":
            # Its call was made in an earlier turn.
            return self._other(event_type, payload)
        state = _ENDINGS.get(str(payload.get("status")), "done")
        data = _Said(payload, "phase", "tool_use_id").else_
        self._end_tool(call, End(no=call.no, at=self._at, state=state, data=data))
        return None

    def _end_answer(self, payload: Mapping[str, Any], state: Ending) -> None:
        """End the answer that is being written, and the texts of it that are open."""
        answer = self._find("answer", agent=self._agent(payload))
        if answer is None:
            return
        for span in list(self._spans.values()):
            text = span.kind in ("text", "thinking") and span.parent == answer.no
            if text and span.state == "open":
                self._write(End(no=span.no, at=self._at, state=state))
        self._write(End(no=answer.no, at=self._at, state=state))

    def _message(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """A message the owner sent into the turn."""
        del event_type
        said = _Said(payload, "text")
        self._open("message", state="done", input=payload.get("text"), data=said.else_)

    def _raw(self, event_type: str, payload: Mapping[str, Any]) -> None:
        if payload.get("protocol") == _REPLY_PREVIEW and is_name(payload.get("preview_id")):
            return self._piece("text", {**payload, "native_item_id": payload["preview_id"]})
        found = codex_event(payload)
        if found is None:
            return self._other(event_type, payload)
        name, read = found
        if name == LOG:
            return self._log(read["text"])
        if name in ("message", "thinking") and "delta" in read:
            return self._piece("thinking" if name == "thinking" else "text", read)
        if name == "tool_use" and self._find("tool", "call_id", read.get("id")) is not None:
            return self._log(str(payload.get("text") or ""))
        return self._read(name, read)

    def _other(self, event_type: str, payload: Mapping[str, Any]) -> None:
        """Anything without a kind of its own: an event with all that it said."""
        agent = self._agent(payload)
        usage = payload.get("usage")
        tokens = _tokens(usage if isinstance(usage, dict) else {})
        if payload.get("usage_scope") == "attempt" and agent is None and tokens:
            total = self._spans.get(ATTEMPT, Span(no=ATTEMPT, kind="attempt")).facts
            summed = {name: total.get(name, 0) + count for name, count in tokens.items()}
            self._write(Note(no=ATTEMPT, at=self._at, facts=summed))
        text = "content" if event_type == "tool_result" else "text"
        name = payload.get("phase") if event_type == "lifecycle" else event_type
        failed = event_type == "error" or holds_error(payload) or payload.get("is_error") is True
        self._open(
            "event",
            name=name if is_name(name) else event_type,
            agent=agent,
            state="failed" if failed else "done",
            output=payload.get(text),
            facts={**tokens, "output_truncated": payload.get("truncated")},
            data=_Said(payload, text, "phase", "truncated").else_,
        )

    def _log(self, text: str) -> None:
        """A runtime's own bookkeeping: one line of a text that grows through the attempt."""
        log = self._find("event", name="runtime_log")
        no = log.no if log else self._open("event", name="runtime_log")
        self._write(Grow(no=no, at=self._at, text=f"{text}\n"))

    # ── spans ─────────────────────────────────────────────────────────────

    def _agent(self, payload: Mapping[str, Any]) -> int | None:
        """The call whose subagent ``payload`` is of. None: the main agent."""
        call_id = payload.get("parent_tool_use_id") or payload.get("agent_thread_id")
        if not is_name(call_id):
            return None
        call = self._find("tool", "call_id", call_id) or self._find("event", "call_id", call_id)
        # A subagent whose call is not known is still not the main agent.
        return (
            call.no
            if call
            else self._open("event", name="agent", state="done", facts={"call_id": call_id})
        )

    def _having(self, kind: Kind, fact: str, value: object) -> list[Span]:
        """The known spans of a kind that have a fact, newest first."""
        if value is None:
            return []
        spans = sorted(self._spans.values(), key=lambda span: span.no, reverse=True)
        return [span for span in spans if span.kind == kind and span.facts.get(fact) == value]

    def _find(
        self, kind: Kind, fact: str | None = None, value: object = None, **fields: object
    ) -> Span | None:
        """The newest span of a kind that has ``fact`` and ``fields``: an open one before others.

        Without a fact, only an open one. Nothing is found by a fact or a name that is None.
        """
        if fact is None:
            if fields.get("name", kind) is None:
                return None
            spans = [
                span
                for span in sorted(self._spans.values(), key=lambda span: -span.no)
                if span.kind == kind and span.state == "open"
            ]
        else:
            spans = self._having(kind, fact, value)
        fitting = [
            span
            for span in spans
            if all(getattr(span, name) == wanted for name, wanted in fields.items())
        ]
        still = [span for span in fitting if span.state == "open"]
        return next(iter(still or fitting), None)

    def _open(self, kind: Kind, *, at: datetime | None = None, **fields: Any) -> int:
        """Open a span and return its number. Without a parent, a subagent's call caused it."""
        self._last_no += 1
        if not fields.get("parent"):
            fields["parent"] = fields.get("agent") or ATTEMPT
        facts = {name: held for name, held in fields.pop("facts", {}).items() if held is not None}
        name = fields.pop("name", None)
        self._write(
            Open(
                no=self._last_no,
                kind=kind,
                at=at or self._at,
                clock=self._clock,
                name=name if is_name(name) else None,
                facts=facts,
                **fields,
            )
        )
        return self._last_no

    def _write(self, record: Record) -> None:
        self._records.append(record)
        if not isinstance(record, Grow):
            # Where in the log the record will stand is not known here, and matters to no reading.
            self._spans[record.no] = apply(self._spans.get(record.no), record, 1)

    def _before(self, milliseconds: int | None) -> datetime | None:
        if self._at is None or milliseconds is None:
            return self._at
        return self._at - timedelta(milliseconds=milliseconds)

    def _since(self, span: Span) -> int | None:
        if self._at is None or span.started_at is None or self._at < span.started_at:
            return None
        return int((self._at - span.started_at) / timedelta(milliseconds=1))


class _Said:
    """What a payload says beside the fields a record has a place for."""

    def __init__(self, payload: Mapping[str, Any], *placed: str) -> None:
        gone = {*placed, "usage_id", "parent_tool_use_id"}
        self.else_ = {
            name: held for name, held in payload.items() if name not in gone and held is not None
        }

    def less(self, *names: str) -> dict[str, Any]:
        return {name: held for name, held in self.else_.items() if name not in names}


def _tokens(usage: object) -> dict[str, int]:
    """The counts ``usage`` has, by the names of their facts."""
    if not isinstance(usage, dict):
        return {}
    found = {
        fact: next((usage[name] for name in names if is_count(usage.get(name))), None)
        for fact, names in _TOKENS.items()
    }
    return {fact: count for fact, count in found.items() if count is not None}


def _grown(answer: Span, tokens: Mapping[str, int]) -> dict[str, int]:
    return {name: count for name, count in tokens.items() if count > answer.facts.get(name, -1)}


def _goes_on(payload: Mapping[str, Any]) -> bool:
    """Whether a result only says that its call works on in the background (Claude Code)."""
    told = payload.get("structured_output")
    if not isinstance(told, dict) or payload.get("is_error"):
        return False
    return is_name(told.get("backgroundTaskId")) or (
        told.get("status") == "async_launched" and is_name(told.get("agentId"))
    )


_READERS: Final[dict[str, Callable[[EventReader, str, Mapping[str, Any]], None]]] = {
    "message": EventReader._block,
    "thinking": EventReader._block,
    "usage": EventReader._usage,
    "tool_use": EventReader._tool_use,
    "tool_result": EventReader._tool_result,
    "tool_output": EventReader._tool_output,
    "lifecycle": EventReader._lifecycle,
    "user_message": EventReader._message,
    "raw": EventReader._raw,
}
