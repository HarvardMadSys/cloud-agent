"""A conversation as the store reads it, for tests of what the Context tab makes of that.

Attempts and spans are named by numbers that the test chooses, and a span's place in the log is its
number. What an attempt adds up to is counted from the answers and marks that are given.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from cloud_agent.domain.carried_context import AttemptContext
from cloud_agent.domain.conversation_context import (
    ContextMark,
    ContextOverview,
    ContextRequest,
    Conversation,
    ConversationTurn,
    Requests,
    TurnAttempt,
    vector,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

NOON: Final = datetime(2026, 12, 29, 12, tzinfo=UTC)


def turn(
    turn_no: int, *attempts: int, totals: Mapping[int, Any] | None = None, **known: Any
) -> ConversationTurn:
    """A turn with a prompt of 10 tokens. ``totals`` are what some attempts add up to."""
    empty = AttemptContext(
        requests=0,
        subagent_requests=0,
        peak_prompt_tokens=None,
        latest_prompt_tokens=None,
        latest_request_at=None,
        context_window=None,
        compactions=0,
        recorded={},
        carried={},
        texts_cut=False,
    )
    told: dict[str, Any] = {
        "job_id": f"j{turn_no}",
        "created_at": NOON + timedelta(hours=turn_no),
        "runtime": "claude-code",
        "model": "m",
        "state": "succeeded",
        "copied": False,
        "prompt_chars": 40,
        "prompt_tokens": 10,
    }
    made = [
        TurnAttempt(id=each, totals=replace(empty, **(totals or {}).get(each, {})))
        for each in attempts
    ]
    return ConversationTurn(turn_no=turn_no, attempts=made, **told | known)


def answer(attempt_id: int, no: int, size: int | None = None, **facts: Any) -> ContextRequest:
    """The request that the span ``no`` answered."""
    said = {} if size is None else {"prompt_tokens": size}
    return ContextRequest(
        attempt_id=attempt_id,
        no=no,
        place=no,
        at=NOON + timedelta(seconds=no),
        compactions=0,
        carried=vector({}),
        facts=said | facts,
        step_ms=None,
    )


def mark(
    attempt_id: int, no: int, name: str, *, tokens: int | None = None, **data: Any
) -> ContextMark:
    """Something that the agent's CLI or the platform told of the context."""
    return ContextMark(
        attempt_id=attempt_id,
        no=no,
        name=name,
        place=no,
        at=NOON + timedelta(seconds=no),
        chars=None if tokens is None else 4 * tokens,
        tokens=tokens,
        compacts=name in ("compaction_start", "compact_boundary"),
        data=data,
    )


def requests_of(
    turns: Sequence[ConversationTurn],
    answers: Sequence[ContextRequest],
    marks: Sequence[ContextMark] = (),
    *,
    listed: Collection[int] | None = None,
) -> Requests:
    """The ``answers`` of the attempts ``listed``, or of all, among those of the conversation."""

    def compactions(attempt_id: int, before: int | None = None) -> int:
        return sum(
            each.compacts and each.attempt_id == attempt_id and (before is None or each.no < before)
            for each in marks
        )

    counted = [
        replace(
            each,
            attempts=[
                TurnAttempt(
                    id=attempt.id,
                    totals=replace(
                        attempt.totals,
                        requests=sum(asked.attempt_id == attempt.id for asked in answers),
                        compactions=compactions(attempt.id),
                    ),
                )
                for attempt in each.attempts
            ],
        )
        for each in turns
    ]
    return Requests(
        Conversation("athr_1", counted),
        [
            replace(asked, compactions=compactions(asked.attempt_id, asked.no))
            for asked in answers
            if listed is None or asked.attempt_id in listed
        ],
    )


def overview(
    turns: Sequence[ConversationTurn],
    answers: Sequence[ContextRequest] = (),
    marks: Sequence[ContextMark] = (),
    *,
    prefixes: Sequence[Any] = (),
) -> ContextOverview:
    """A conversation with all its requests."""
    requests = requests_of(turns, answers, marks)
    sized = any("prompt_tokens" in asked.facts for asked in answers)
    return ContextOverview(
        conversation=requests.conversation,
        requests=requests,
        largest=requests if sized else None,
        marks=marks,
        prefixes=prefixes,
    )
