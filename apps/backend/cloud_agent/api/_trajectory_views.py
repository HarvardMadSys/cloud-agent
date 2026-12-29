"""Attempts, spans and records as the API returns them.

A page of a conversation and a stream's records are written as text: the store hands over inputs,
outputs and records as JSON, and a copy is cheaper than a parse and a dump. PostgreSQL prints a
``jsonb`` value on one line, with every control character escaped.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, cast

from cloud_agent.schemas.trajectory import AgentTurnAttempt, SpanFacts, SpanView

if TYPE_CHECKING:
    from cloud_agent.domain.trajectory import (
        AttemptLog,
        AttemptTime,
        AttemptTrajectory,
        HistoryPage,
        StoredRecord,
        ToldSpan,
    )
    from cloud_agent_shared.trajectory.spans import Span


def timing_fields(time: AttemptTime) -> dict[str, Any]:
    """The fields of ``AgentTrajectoryAttemptTiming``."""
    return {
        "attempt_id": time.id,
        "attempt_no": time.no,
        "status": time.status,
        "continuity_mode": time.continuity_mode,
        "context_status": time.context_status,
        "started_at": time.started_at.isoformat(),
        "duration_ms": time.duration_ms,
        "tool_time_ms": time.tools_ms,
        "tool_timing_exact": time.tools_exact,
    }


def span_view(span: Span) -> SpanView:
    """The span without the facts that only the admin pages show."""
    facts = {name: held for name, held in span.facts.items() if name != "member_window"}
    return SpanView(
        no=span.no,
        kind=span.kind,
        name=span.name,
        parent=span.parent,
        agent=span.agent,
        state=span.state,
        started_at=span.started_at,
        duration_ms=span.duration_ms,
        clock=span.clock,
        facts=cast("SpanFacts", facts),
    )


def trajectory_fields(trajectory: AttemptTrajectory) -> dict[str, Any]:
    """The fields of ``AgentAttemptTrajectory``."""
    spans = list(map(span_view, trajectory.spans))
    return timing_fields(trajectory.time) | {"spans": spans, "spans_cut": trajectory.cut}


def turn_attempt_json(time: AttemptTime, *, job_id: str, turn_no: int) -> str:
    """The JSON of ``AgentTurnAttempt``."""
    fields = timing_fields(time)
    return AgentTurnAttempt(job_id=job_id, turn_no=turn_no, **fields).model_dump_json()


def history_json(page: HistoryPage) -> str:
    """The JSON of ``AgentThreadTrajectory``."""
    attempts = ",".join(map(_attempt_log_json, page.attempts))
    place = None if page.next is None else str(page.next)
    return f'{{"attempts":[{attempts}],"next":{json.dumps(place)}}}'


def _attempt_log_json(log: AttemptLog) -> str:
    spans = ",".join(map(_told_span_json, log.spans))
    head = turn_attempt_json(log.time, job_id=log.job_id, turn_no=log.turn_no)
    return f'{head[:-1]},"seq":{log.seq:d},"spans":[{spans}]}}'


def _told_span_json(told: ToldSpan) -> str:
    head = span_view(told.span).model_dump_json()
    return (
        f'{head[:-1]},"input":{told.input or "null"},"output":{told.output or "null"}'
        f',"data":{told.data}}}'
    )


def record_json(record: StoredRecord, *, stored_at: bool = False) -> str:
    """The JSON of one of ``RecordView``."""
    head: dict[str, Any] = {
        "attempt_id": record.attempt_id,
        "seq": record.seq,
        "no": record.no,
        "record": record.record,
    }
    if record.at is not None:
        head["at"] = record.at.isoformat()
    if stored_at:
        head["stored_at"] = record.stored_at.isoformat()
    written = json.dumps(head, separators=(",", ":"))
    return written if record.value == "{}" else f"{written[:-1]},{record.value[1:]}"
