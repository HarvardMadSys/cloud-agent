"""A batch insert answered with fewer rows than it sent says so, rather than run out of rows."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.storage._sql.events import insert_events


async def test_a_batch_short_of_rows_fails_with_what_it_got():
    """One number stored and two events new, but one row back: a clear error, not StopIteration."""
    conn = SimpleNamespace(
        fetch=AsyncMock(
            return_value=[
                {"id": 11, "seq": 4, "client_seq": None},
                {"id": 5, "seq": None, "client_seq": 7},
            ]
        )
    )
    events = [
        ReportedEvent("message", {"text": "stored"}, 7),
        ReportedEvent("message", {"text": "new"}, 8),
        ReportedEvent("message", {"text": "unnumbered"}, None),
    ]

    with pytest.raises(
        RuntimeError, match="a batch of 3 events inserted 1 rows and found 1 stored"
    ):
        await insert_events(conn, job_id="job", attempt_id=1, events=events)
