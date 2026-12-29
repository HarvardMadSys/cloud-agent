"""A reader of a conversation's trajectory that follows it as the web app does, from JSON alone."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter

from cloud_agent.schemas.trajectory import AgentThreadTrajectory, RecordView
from cloud_agent_shared.trajectory.records import ATTEMPT, End, Grow, Note, Open, read_record
from cloud_agent_shared.trajectory.spans import Content, Span, apply

_RECORD: TypeAdapter[Any] = TypeAdapter(RecordView)


@dataclass
class HeldAttempt:
    """What is known of one attempt."""

    #: The log up to here is in the spans.
    seq: int = 0
    spans: dict[int, Span] = field(default_factory=lambda: {ATTEMPT: Span(no=0, kind="attempt")})
    contents: dict[int, Content] = field(default_factory=lambda: {ATTEMPT: Content()})


class TrajectoryReader:
    """Keeps the attempts that pages and records tell of."""

    def __init__(self) -> None:
        self.attempts: dict[int, HeldAttempt] = {}

    def page(self, page: dict[str, Any]) -> str | None:
        """Add a page of history, and answer with the place of the next one."""
        assert AgentThreadTrajectory.model_validate(page)
        for log in page["attempts"]:
            held = self.attempts.setdefault(log["attempt_id"], HeldAttempt(seq=log["seq"]))
            assert held.seq == log["seq"], "every part of an attempt is as of one moment"
            for told in log["spans"]:
                span = {name: told[name] for name in told.keys() - {"input", "output", "data"}}
                span["started_at"] = told["started_at"] and datetime.fromisoformat(
                    told["started_at"]
                )
                held.spans[told["no"]] = Span(**span)
                held.contents[told["no"]] = Content(
                    input=told["input"], output=told["output"], data=told["data"]
                )
        following: str | None = page["next"]
        return following

    def record(self, told: dict[str, Any]) -> None:
        """Add one record of a stream."""
        assert _RECORD.validate_python(told)
        held = self.attempts.setdefault(told["attempt_id"], HeldAttempt())
        value = {name: said for name, said in told.items() if name not in ("attempt_id", "seq")}
        record, seq = read_record(value), told["seq"]
        assert seq > held.seq, "a stream tells each record once"
        held.seq = seq
        span = held.spans.get(record.no)
        content = held.contents.get(record.no, Content())
        ends = span is None or span.state == "open"
        if isinstance(record, Grow):
            if span is not None and ends:
                before = "" if record.reset else content.output or ""
                held.contents[record.no] = replace(content, output=before + record.text)
            return
        data = {**content.data, **record.data}
        if isinstance(record, Open) and span is None:
            content = Content(input=record.input, output=record.output, data=data)
        elif isinstance(record, Note):
            content = replace(content, data=data)
        elif isinstance(record, End) and ends:
            output = content.output if record.output is None else record.output
            content = replace(content, output=output, data=data)
        held.contents[record.no] = content
        # Where a span's records stand is not told on a page, so it is not kept here either.
        held.spans[record.no] = replace(apply(span, record, seq), opened=0, ended=None)
