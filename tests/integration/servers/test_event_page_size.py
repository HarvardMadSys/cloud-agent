"""A page of events ends by the size of its events too, and says whether more may follow."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api

from cloud_agent.schemas.events import AgentJobEventsResponse, AgentThreadEventsResponse

if TYPE_CHECKING:
    from pydantic import BaseModel
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: What the payloads of a page may take before its last event.
_PAGE_BYTES = 4 * 1024 * 1024


async def _store(api: Api, turn: dict[str, Any], *, count: int, characters: int) -> None:
    """Add ``count`` messages of ``characters`` characters, each three bytes long, to the turn."""
    await api.pool.execute(
        """
        INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
        SELECT $1, $2, 1000 + n, 'message', jsonb_build_object('n', n, 'text', repeat('界', $4))
        FROM generate_series(1, $3) AS n
        """,
        turn["job_id"],
        turn["attempt_id"],
        count,
        characters,
    )


def _payload_bytes(events: list[dict[str, Any]]) -> int:
    return sum(len(json.dumps(event["payload"], ensure_ascii=False).encode()) for event in events)


@pytest.mark.parametrize(
    ("path", "model"),
    [("thread/events", AgentThreadEventsResponse), ("events", AgentJobEventsResponse)],
)
async def test_large_events_come_in_smaller_pages(api: Api, path: str, model: type[BaseModel]):
    job = await api.create()
    turn = await api.start(job)
    await _store(api, turn, count=25, characters=60_000)

    pages: list[dict[str, Any]] = []
    cursor = 0
    while not pages or pages[-1]["has_more"]:
        answer = await api.client.get(
            f"/v1/agent/jobs/{job['id']}/{path}", params={"after": cursor, "limit": 1000}
        )
        assert answer.status_code == 200, answer.text[:200]
        page = answer.json()
        assert _payload_bytes(page["events"][:-1]) < _PAGE_BYTES
        # The page is put together from stored text: it has the published fields, and no others.
        assert model.model_validate(page).model_dump(mode="json") == page
        assert page["next_cursor"] == page["events"][-1]["id"]
        pages.append(page)
        cursor = page["next_cursor"]

    assert len(pages) == 2
    stored = await api.pool.fetch(
        "SELECT id, payload FROM agent_job_events WHERE job_id = $1 ORDER BY id", job["id"]
    )
    assert [(event["id"], event["payload"]) for page in pages for event in page["events"]] == [
        (row["id"], json.loads(row["payload"])) for row in stored
    ]


@pytest.mark.parametrize("path", ["thread/events", "events"])
async def test_a_page_says_whether_more_events_may_follow(api: Api, path: str):
    job = await api.create()
    turn = await api.start(job)
    await _store(api, turn, count=5, characters=1)
    url = f"/v1/agent/jobs/{job['id']}/{path}"

    whole = (await api.client.get(url)).json()
    assert whole["has_more"] is False
    ids = [event["id"] for event in whole["events"]]

    # As many events as were asked for: the log may go on.
    full = (await api.client.get(url, params={"limit": len(ids)})).json()
    assert full == {**whole, "has_more": True}
    after = (await api.client.get(url, params={"after": ids[-1]})).json()
    assert after == {"events": [], "next_cursor": ids[-1], "has_more": False}
