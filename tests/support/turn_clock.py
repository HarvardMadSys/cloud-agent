"""A turn's clock whose times are easy to state."""

from __future__ import annotations

from datetime import UTC, datetime

from cloud_agent_host.observe.turn_clock import TurnClock

#: Reads zero on the monotonic clock at midnight, so ``mono=1.5`` is ``00:00:01.5``.
MIDNIGHT = TurnClock(anchor_utc=datetime(2026, 1, 1, tzinfo=UTC), anchor_mono=0.0)
