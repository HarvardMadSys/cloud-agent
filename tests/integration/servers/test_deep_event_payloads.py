"""A tool input nested deeper than Python's recursion limit leaves its thread readable.

A page of a thread's events is serialized by pydantic, which refuses a payload
nested past 255 levels: once one was stored, every later read of the thread's
history answered 500. What is stored now nests no deeper than
``MAX_EVENT_PAYLOAD_DEPTH``, and the deeper part is kept as its JSON text. These
store such a tool call through the route a runner calls, the way the runner
encodes it and the way a worker that does not flatten it would send it, over
the real store, and read it back through the owner's routes. A row stored
before payloads were flattened is flattened as its page is read.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api, pool as pool

from cloud_agent_host import control_plane_client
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


def _encoded(sender: str, payload: dict[str, Any]) -> bytes:
    """One event of an upload, as the runner encodes it or as it was reported."""
    if sender == "runner":
        return control_plane_client._event_json("tool_use", payload, 1)
    return json.dumps({"event_type": "tool_use", "payload": payload, "event_seq": 1}).encode()


async def _report(api: Api, turn: dict[str, Any], sender: str, payload: dict[str, Any]) -> None:
    upload = await api.client.post(
        f"/v1/agent/worker/jobs/{turn['job_id']}/events:batch",
        content=b'{"events":[' + _encoded(sender, payload) + b"]}",
        headers={
            "Authorization": f"Bearer {turn['worker_token']}",
            "Content-Type": "application/json",
        },
    )
    assert upload.status_code == 201, upload.text


async def _tool_inputs(api: Api, job: dict[str, Any], path: str) -> dict[str, Any]:
    """The payload of each tool call on a page of the job's events, by its id."""
    page = await api.client.get(f"/v1/agent/jobs/{job['id']}/{path}")
    assert page.status_code == 200, (path, page.text[:200])
    return {
        event["payload"]["tool_use_id"]: event["payload"]
        for event in page.json()["events"]
        if event["event_type"] == "tool_use"
    }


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


@pytest.mark.parametrize(
    ("sender", "levels"),
    [("runner", 300), ("unflattened", 5000)],
    ids=["past-the-serializer-runner", "past-the-recursion-limit-unflattened"],
)
async def test_a_deep_tool_input_is_stored_and_the_thread_still_reads(
    api: Api, sender: str, levels: int
):
    job = await api.create()
    turn = await api.start(job)
    payload = {"tool_use_id": "toolu_1", "name": "X", "input": {"q": _nested(levels)}}

    await _report(api, turn, sender, payload)

    for path in ("thread/events", "events"):
        stored = (await _tool_inputs(api, job, path))["toolu_1"]
        _assert_flattened(stored, levels)


async def test_a_row_stored_deeper_than_the_serializer_goes_is_flattened_as_it_is_read(
    api: Api,
):
    job = await api.create()
    turn = await api.start(job)
    shallow = {"tool_use_id": "toolu_1", "name": "X", "input": {"q": "shallow"}}
    await _report(api, turn, "runner", shallow)
    # Stored as a worker's events were before what is stored was bounded.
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
        json.dumps({"tool_use_id": "toolu_2", "name": "X", "input": {"q": _nested(300)}}),
    )

    for path in ("thread/events", "events"):
        stored = await _tool_inputs(api, job, path)
        assert stored["toolu_1"] == shallow
        _assert_flattened(stored["toolu_2"], 300)
