"""Outcomes a test's stand-in for the relayed turn stream returns."""

from __future__ import annotations

from cloud_agent_host.turn.turn_stream import _TurnOutcome


def completed_turn() -> _TurnOutcome:
    """A turn that ended with success and printed nothing."""
    frame = {"kind": "result", "status": "completed", "exit_code": 0}
    return _TurnOutcome(0, "", [], frame, None)
