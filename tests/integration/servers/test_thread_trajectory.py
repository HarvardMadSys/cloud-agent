"""A conversation's trajectory as its owner reads and follows it, from what a host sent."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api
from tests.support.trajectory_reader import TrajectoryReader

from cloud_agent.api import trajectories, turn_stream
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.schemas.trajectory import AgentAttemptRecords, AgentThreadTrajectory
from cloud_agent.storage._sql.trajectory_events import forget_records

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_USAGE = {"input_tokens": 5, "output_tokens": 2, "usage_id": "m1"}
_CALL = {"id": "call_1", "name": "Bash", "input": {"command": "ls"}}
_ANSWER = [
    ("thinking", {"text": "Look first."}),
    ("tool_use", _CALL),
    ("tool_result", {"tool_use_id": "call_1", "content": "README.md", "is_error": False}),
    ("message", {"text": "One file.\n\u2028界"}),
    ("usage", _USAGE),
]


@pytest.fixture
def reads(api: Api) -> Api:
    """The API with the reads under test."""
    api.app.include_router(trajectories.router)
    api.app.include_router(turn_stream.router)
    return api


async def _send(api: Api, turn: dict[str, Any], *events: tuple[str, Any], start: int = 1) -> None:
    sent = [
        {"event_seq": seq, "event_type": type_, "payload": payload}
        for seq, (type_, payload) in enumerate(events, start=start)
    ]
    answer = await api.client.post(
        f"/v1/agent/worker/jobs/{turn['job_id']}/events:batch",
        json={"events": sent},
        headers={"Authorization": f"Bearer {turn['worker_token']}"},
    )
    assert answer.status_code == 201, answer.text


async def _page(api: Api, job_id: str, **asked: Any) -> dict[str, Any]:
    answer = await api.client.get(f"/v1/tasks/{job_id}/trajectory", params=asked)
    assert answer.status_code == 200, answer.text
    page: dict[str, Any] = answer.json()
    # The page is put together from stored text: it has the published fields, and no others.
    whole = AgentThreadTrajectory.model_validate(page).model_dump(mode="json")
    assert whole.keys() == page.keys()
    assert [log.keys() for log in whole["attempts"]] == [log.keys() for log in page["attempts"]]
    return page


async def _stream(api: Api, job_id: str, **asked: Any) -> list[tuple[str, str | None, Any]]:
    """What the stream of a turn that has ended says."""
    answer = await api.client.get(f"/v1/turns/{job_id}/trajectory/stream", **asked)
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"].startswith("text/event-stream")
    assert answer.headers["cache-control"] == "no-cache, no-transform"
    assert "etag" not in answer.headers, "a tag would need the whole stream first"
    told = []
    for frame in answer.text.removesuffix("\n\n").split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.split("\n"))
        told.append((fields["event"], fields.get("id"), json.loads(fields["data"])))
    return told


def _outputs(reader: TrajectoryReader, attempt_id: int) -> dict[str, Any]:
    held = reader.attempts[attempt_id]
    return {
        span.kind: held.contents[no].output
        for no, span in held.spans.items()
        if held.contents[no].output is not None
    }


async def test_a_page_and_the_stream_after_it_tell_of_everything_once(reads: Api) -> None:
    job = await reads.create()
    turn = await reads.start(job)
    await _send(reads, turn, *_ANSWER[:2])

    reader = TrajectoryReader()
    page = await _page(reads, job["id"])
    assert reader.page(page) is None
    [log] = page["attempts"]
    assert (log["job_id"], log["turn_no"], log["status"]) == (job["id"], 1, "running")
    assert [span["kind"] for span in log["spans"]] == ["answer", "thinking", "tool"]
    assert (log["spans"][-1]["state"], log["spans"][-1]["input"]) == ("open", _CALL["input"])

    await _send(reads, turn, *_ANSWER[2:], start=3)
    await reads.finish(turn)
    place = f"{log['attempt_id']}.{log['seq']}"
    told = await _stream(reads, job["id"], params={"after": place})
    for name, _, said in told:
        if name == "record":
            reader.record(said)

    assert _outputs(reader, log["attempt_id"]) == {
        "thinking": "Look first.",
        "tool": "README.md",
        "text": "One file.\n\u2028界",
    }
    assert [name for name, _, _ in told if name != "record"] == ["attempt", "turn"]
    assert told[-1][2]["state"] == "succeeded"

    # Read anew, it is the same, and nobody is told of a record they have.
    anew = TrajectoryReader()
    assert anew.page(await _page(reads, job["id"])) is None
    assert anew.attempts == reader.attempts
    last = next(place for _, place, _ in reversed(told) if place is not None)
    rest = await _stream(reads, job["id"], headers={"Last-Event-ID": last})
    assert [name for name, _, _ in rest] == ["attempt", "turn"]


async def test_a_conversation_is_read_page_by_page_and_again_only_from_its_last_turn(
    reads: Api,
) -> None:
    jobs = [await reads.create()]
    turn = await reads.start(jobs[0])
    await _send(reads, turn, *_ANSWER)
    await reads.finish(turn)
    answer = await reads.send(jobs[0]["thread_id"], "and now?")
    assert answer.status_code in (200, 201), answer.text
    second = (await reads.turns(jobs[0]["thread_id"]))[-1]
    turn = await reads.start(second)
    await _send(reads, turn, *_ANSWER)

    whole = await _page(reads, second["id"])
    assert [log["turn_no"] for log in whole["attempts"]] == [2, 1]

    pages, before = [], None
    while not pages or before is not None:
        asked = {} if before is None else {"before": before}
        pages.append(await _page(reads, jobs[0]["id"], limit=4, **asked))
        before = pages[-1]["next"]
    assert len(pages) > 2
    spans = [
        (log["attempt_id"], span)
        for page in pages
        for log in page["attempts"]
        for span in log["spans"]
    ]
    assert spans == [
        (log["attempt_id"], span) for log in whole["attempts"] for span in log["spans"]
    ]

    newer = await _page(reads, second["id"], after=whole["attempts"][1]["attempt_id"])
    assert newer["attempts"] == whole["attempts"][:1]


async def test_an_unchanged_page_is_not_sent_again(reads: Api) -> None:
    job = await reads.create()
    turn = await reads.start(job)
    url = f"/v1/tasks/{job['id']}/trajectory"
    first = await reads.client.get(url)
    held = {"If-None-Match": first.headers["etag"]}

    assert first.headers["cache-control"] == "private, no-cache"
    assert (await reads.client.get(url, headers=held)).status_code == 304
    await _send(reads, turn, *_ANSWER)
    assert (await reads.client.get(url, headers=held)).status_code == 200


async def test_the_log_is_read_as_it_is_stored(reads: Api) -> None:
    job = await reads.create()
    turn = await reads.start(job)
    await _send(reads, turn, *_ANSWER)
    url = f"/v1/turns/{job['id']}/attempts/{turn['attempt_id']}/records"

    records: list[dict[str, Any]] = []
    more = True
    while more:
        after = records[-1]["seq"] if records else 0
        answer = await reads.client.get(url, params={"limit": 3, "after": after})
        assert answer.headers["cache-control"] == "no-store"
        page = answer.json()
        assert AgentAttemptRecords.model_validate(page)
        records += page["records"]
        more = page["has_more"]
    stored = await reads.pool.fetch(
        "SELECT seq, no, record, at, stored_at, value FROM agent_records WHERE attempt_id = $1 ORDER BY seq",
        turn["attempt_id"],
    )
    assert [record["seq"] for record in records] == [row["seq"] for row in stored]
    for record, row in zip(records, stored, strict=True):
        assert (record["no"], record["record"]) == (row["no"], row["record"])
        assert record["stored_at"] == row["stored_at"].isoformat()
        assert json.loads(row["value"]).items() <= record.items()

    call = next(record["no"] for record in records if record.get("kind") == "tool")
    alone = (await reads.client.get(url, params={"span": [call]})).json()
    assert alone["records"] == [r for r in records if r["no"] == call]
    assert (alone["has_more"], alone["whole"]) == (False, True)
    # The control plane's own spans have numbers below 0.
    own = await reads.client.get(url, params={"span": [-1]})
    assert own.json() == {"records": [], "has_more": False, "whole": True}


@pytest.mark.parametrize(
    "path",
    [
        "tasks/{turn}/trajectory",
        "turns/{turn}/attempts/1/records",
        "turns/{turn}/trajectory/stream",
    ],
)
async def test_only_the_owner_reads_a_turn(reads: Api, path: str) -> None:
    job = await reads.create()
    turn = await reads.start(job)
    path = path.replace("/1/", f"/{turn['attempt_id']}/")
    signed_in = {"user_id": "another", "role": "free", "authenticated": True}
    reads.app.dependency_overrides[authenticate_agent_owner] = lambda: signed_in

    for job_id in (job["id"], "ajob_none"):
        answer = await reads.client.get("/v1/" + path.replace("{turn}", job_id))
        assert answer.status_code == 404


@pytest.mark.parametrize(
    "asked",
    [
        "tasks/{turn}/trajectory?after=-1",
        "tasks/{turn}/trajectory?before=1.2",
        "tasks/{turn}/trajectory?before=9999999999999999999.1.1",
        "tasks/{turn}/trajectory?before=1.1.9999999999",
        "tasks/{turn}/trajectory?limit=1001",
        "turns/{turn}/attempts/0/records",
        "turns/{turn}/attempts/1/records?after=2147483648",
        "turns/{turn}/attempts/1/records?span=2147483648",
        "turns/{turn}/attempts/1/records?limit=0",
        "turns/{turn}/trajectory/stream?after=1",
        "turns/{turn}/trajectory/stream?after=1.-1",
    ],
)
async def test_a_place_that_cannot_be_is_refused(reads: Api, asked: str) -> None:
    job = await reads.create()
    answer = await reads.client.get("/v1/" + asked.replace("{turn}", job["id"]))
    assert answer.status_code == 422, answer.text


async def test_a_turn_that_has_not_begun_has_no_attempts(reads: Api) -> None:
    job = await reads.create()
    assert await _page(reads, job["id"]) == {"attempts": [], "next": None}
    for part in ("records", "trajectory?kind=tool"):
        answer = await reads.client.get(f"/v1/turns/{job['id']}/attempts/1/{part}")
        assert answer.status_code == 404


async def test_a_turn_whose_log_is_not_whole_says_so_until_it_is_made(reads: Api) -> None:
    """A control plane of an earlier release stored part of it, and left no records of that."""
    job = await reads.create()
    turn = await reads.start(job)
    attempt_id = turn["attempt_id"]
    await _send(reads, turn, *_ANSWER[:2])
    async with reads.pool.acquire() as conn, conn.transaction():
        await forget_records(conn, attempt_id)
    await _send(reads, turn, *_ANSWER[2:], start=3)
    await reads.finish(turn)
    url = f"/v1/turns/{job['id']}/attempts/{attempt_id}/trajectory?kind=tool"

    records = f"/v1/turns/{job['id']}/attempts/{attempt_id}/records"

    [log] = (await _page(reads, job["id"]))["attempts"]
    told = await _stream(reads, job["id"], params={"after": f"{attempt_id}.2"})
    alone = (await reads.client.get(url)).json()
    assert (await reads.client.get(records)).json()["whole"] is False

    assert (log["status"], log["whole"], log["seq"], log["spans"]) == ("finished", False, 0, [])
    assert (log["tool_time_ms"], alone["whole"], alone["spans"]) == (None, False, [])
    assert [name for name, _, _ in told] == ["attempt", "turn"]
    assert told[0][2]["whole"] is False

    await reads.store.trajectory_conversion.convert(before=None, window=100, max_events=10_000)

    [log] = (await _page(reads, job["id"]))["attempts"]
    assert (log["whole"], len(log["spans"])) == (True, 4)
    assert len((await reads.client.get(url)).json()["spans"]) == 1
    assert (await reads.client.get(records)).json()["whole"] is True


async def test_a_log_that_is_lost_between_two_pages_is_told_of_on_the_second(reads: Api) -> None:
    """Its reader holds the first part of a log that is gone."""
    job = await reads.create()
    turn = await reads.start(job)
    await _send(reads, turn, *_ANSWER)
    first = await _page(reads, job["id"], limit=2)
    async with reads.pool.acquire() as conn, conn.transaction():
        await forget_records(conn, turn["attempt_id"])

    second = await _page(reads, job["id"], before=first["next"])

    [log] = second["attempts"]
    assert (log["whole"], log["seq"], log["spans"], second["next"]) == (False, 0, [], None)
