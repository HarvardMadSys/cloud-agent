"""A clock for the HTTP bridge session's close that passes without waiting."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

from cloud_agent_host.runtimes.http_bridge import session as http_bridge_session

if TYPE_CHECKING:
    import pytest


def pass_bridge_close_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let ``HttpAgentLiveSession.close`` run its whole wait on a clock its own sleeps move.

    A stand-in process never exits by itself, so each close waits out the time the
    server gets to flush, then kills it. It still does both, in no real time.
    """
    now = 0.0

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr(
        http_bridge_session, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep)
    )
