"""Recorded child activity must not become the conversation's assistant answer."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cloud_agent.storage._sql.events import mirror_landed_event


async def _statements(payload: dict) -> list[tuple]:
    """What a landed ``message`` event with ``payload`` writes to the transcript."""
    conn = SimpleNamespace(execute=AsyncMock())
    await mirror_landed_event(
        conn, job_id="job", event_id=42, event_type="message", payload=payload
    )
    return [call.args for call in conn.execute.await_args_list]


@pytest.mark.parametrize(
    "owner",
    [
        {"parent_tool_use_id": "delegate-call"},
        # A Codex subagent thread, before and after its spawning call is known.
        {"agent_thread_id": "child-thread"},
        {"agent_thread_id": "child-thread", "parent_tool_use_id": "call-spawn"},
    ],
)
async def test_subagent_reply_is_not_mirrored_into_the_transcript(owner):
    """Fallback transcript reads and goal reports receive only the main answer."""
    assert await _statements({"text": "The child agent's findings", **owner}) == []


@pytest.mark.parametrize("field", ["parent_tool_use_id", "agent_thread_id"])
@pytest.mark.parametrize("parent", ["", {"id": "invalid"}])
async def test_main_reply_keeps_its_transcript_mirror_without_a_recorded_parent(parent, field):
    """Missing or malformed parent metadata must not hide a main answer."""
    bump, mirror = await _statements({"text": "The main answer", field: parent, "truncated": True})
    # The conversation before the message, whose foreign key locks the job.
    assert "UPDATE agent_threads" in bump[0]
    assert "INSERT INTO agent_thread_messages" in mirror[0]
    assert mirror[1:] == ("job", "The main answer", True, None, None, 42)
