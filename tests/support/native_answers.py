"""Answer a turn's native question as the supervisor does: claim it, then deliver the claim."""

from __future__ import annotations

from typing import Any

from cloud_agent_host.drivers import HarnessTurn, InputOutcome


def answer_question(
    turn: HarnessTurn[Any], request_id: str, answers: dict[str, list[str]], *, reject: bool = False
) -> InputOutcome:
    """``MemberSessions.answer_question``, without its ownership lock."""
    claim = turn.claim_question_answer(request_id, answers, reject=reject)
    if isinstance(claim, InputOutcome):
        return claim
    return turn.deliver_question_answer(claim)
