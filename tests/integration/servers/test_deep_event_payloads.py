"""A tool input nested deeper than Python's recursion limit leaves its conversation readable.

What is stored nests no deeper than ``MAX_EVENT_PAYLOAD_DEPTH``, the deeper part
kept as its JSON text. So is what is read from a row that was stored deeper.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api

from cloud_agent.api import trajectories
from cloud_agent_host.cli_events.stream_redaction import Row
from cloud_agent_host.turn_log import TurnLog
from cloud_agent_shared.event_payloads import FLATTENING_NOTICE, MAX_EVENT_PAYLOAD_DEPTH

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _nested(levels: int) -> Any:
    value: Any = "leaf"
    for _ in range(levels):
        value = [value]
    return value


def _depth(value: Any) -> int:
    """How many levels of objects and arrays ``value`` nests, counted without recursing."""
    deepest, pending = 0, [(value, 1)]
    while pending:
        item, level = pending.pop()
        if isinstance(item, dict | list):
            deepest = max(deepest, level)
            children = item.values() if isinstance(item, dict) else item
            pending.extend((child, level + 1) for child in children)
    return deepest


async def _report(api: Api, turn: dict[str, Any], payload: dict[str, Any]) -> None:
    """Report a call as a host of an earlier release does, which may leave it as deep as it is."""
    await _upload(
        api,
        turn,
        "events:batch",
        {"events": [{"event_type": "tool_use", "payload": payload, "event_seq": 1}]},
    )


async def _log(api: Api, turn: dict[str, Any], payload: dict[str, Any]) -> None:
    """Report a call in the log that the host writes."""
    records = TurnLog("claude-code").event(Row("tool_use", payload, None))
    await _upload(
        api, turn, "records", {"number": 1, "records": [json.loads(each) for each in records]}
    )


async def _upload(api: Api, turn: dict[str, Any], path: str, body: dict[str, Any]) -> None:
    upload = await api.client.post(
        f"/v1/agent/worker/jobs/{turn['job_id']}/{path}",
        json=body,
        headers={"Authorization": f"Bearer {turn['worker_token']}"},
    )
    assert upload.status_code == 201, upload.text


async def _tool_inputs(api: Api, job: dict[str, Any]) -> list[Any]:
    """What each call of the conversation was given, as its owner reads it."""
    api.app.include_router(trajectories.router)
    page = await api.client.get(f"/v1/agent/jobs/{job['id']}/thread/trajectory")
    assert page.status_code == 200, page.text[:200]
    [log] = page.json()["attempts"]
    return [span["input"] for span in log["spans"] if span["kind"] == "tool"]


def _assert_flattened(stored: Any, levels: int) -> None:
    """``stored`` is ``{"input": {"q": _nested(levels)}}`` flattened at the bound."""
    assert _depth(stored) == MAX_EVENT_PAYLOAD_DEPTH
    # The payload is the first level and its input the second: the array under
    # ``q`` is kept down to the deepest level, which holds the rest of it as
    # text.
    node = stored["input"]["q"]
    for _ in range(MAX_EVENT_PAYLOAD_DEPTH - 3):
        node = node[0]
    rest = _nested(levels - MAX_EVENT_PAYLOAD_DEPTH + 2)
    assert node == [json.dumps(rest) + FLATTENING_NOTICE]


async def test_a_deep_tool_input_is_stored_and_the_thread_still_reads(api: Api):
    """Whether the host cut it as it wrote the log, or the control plane as it stored an event."""
    for levels, tell in ((5000, _log), (5000, _report)):
        job = await api.create()
        turn = await api.start(job, writes_records=tell is _log)
        payload = {"tool_use_id": "toolu_1", "name": "X", "input": {"q": _nested(levels)}}

        await tell(api, turn, payload)

        [told] = await _tool_inputs(api, job)
        _assert_flattened({"input": told}, levels)
        await api.finish(turn)


async def test_a_row_stored_deeper_than_the_bound_is_flattened_as_its_log_is_made(api: Api):
    job = await api.create()
    turn = await api.start(job)
    shallow = {"tool_use_id": "toolu_1", "name": "X", "input": {"q": "shallow"}}
    await _report(api, turn, shallow)
    await api.finish(turn)
    deep = {"tool_use_id": "toolu_2", "name": "X", "input": {"q": _nested(300)}}
    # Stored as events were before what is stored was bounded, and before there were records.
    await api.pool.execute(
        """
        INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
        SELECT job_id, attempt_id,
               (SELECT MAX(seq) + 1 FROM agent_job_events WHERE attempt_id = event.attempt_id),
               'tool_use', $2::text::jsonb
        FROM agent_job_events AS event
        WHERE job_id = $1 AND event_type = 'tool_use'
        """,
        job["id"],
        json.dumps(deep),
    )
    await api.pool.execute("DELETE FROM agent_spans")
    await api.pool.execute("DELETE FROM agent_records")
    conversion = api.store.trajectory_conversion
    assert (await conversion.convert(before=None, window=10, max_events=100)).attempts == 1

    read, flattened = await _tool_inputs(api, job)
    assert read == shallow["input"]
    _assert_flattened({"input": flattened}, 300)
