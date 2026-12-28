"""A shared turn's activation boundary closes once, whoever closes it."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from cloud_agent_host.manager_api.turns import _TurnStream
from cloud_agent_host.supervisor.member_sessions import SharedTurnBoundaryError


def _stream(owner: Any) -> _TurnStream:
    return _TurnStream(owner, "athr_source", "lease", SimpleNamespace())  # type: ignore[arg-type]


def test_the_stream_end_does_not_abort_a_turn_its_frames_are_completing() -> None:
    completing, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def complete_turn(*_args: Any) -> str:
        calls.append("complete")
        completing.set()
        release.wait(60)
        return "telemetry"

    stream = _stream(
        SimpleNamespace(complete_turn=complete_turn, abort_turn=lambda *_a: calls.append("abort"))
    )
    completed: list[Any] = []
    frames = threading.Thread(
        target=lambda: completed.append(stream.close_boundary(completed=True))
    )
    frames.start()
    assert completing.wait(30)
    ended = threading.Thread(target=lambda: stream.close_boundary(completed=False))
    ended.start()
    release.set()
    frames.join(30)
    ended.join(30)

    assert calls == ["complete"]
    assert completed == ["telemetry"]


def test_a_failed_boundary_closes_it_and_another_failure_leaves_it_open() -> None:
    telemetry: Any = object()
    attempts: list[str] = []

    def abort_turn(*_args: Any) -> None:
        attempts.append("abort")
        if len(attempts) == 1:
            raise RuntimeError("docker went away")
        raise SharedTurnBoundaryError("boundary failed", telemetry)

    stream = _stream(SimpleNamespace(abort_turn=abort_turn))

    with pytest.raises(RuntimeError):
        stream.close_boundary(completed=False)
    with pytest.raises(SharedTurnBoundaryError):
        stream.close_boundary(completed=False)
    assert stream.close_boundary(completed=False) is None
    assert attempts == ["abort", "abort"]
