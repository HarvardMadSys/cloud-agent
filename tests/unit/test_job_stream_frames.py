"""A job stream's frames carry the stored payload text as it is, and stay frames.

The stream used to decode every stored payload, validate it into the event
model and encode it again, for every frame of every open stream. Now the
payload's ``jsonb`` text is spliced into the frame. What has to hold:

* a frame is one SSE event whatever its payload holds (line breaks, the line
  and paragraph separators, control characters, non-ASCII, long text), for a
  reader that follows the specification and for the web client's split;
* its data parses to exactly what the old rendering sent, field by field;
* a stored name outside the pattern is still sent as ``malformed``;
* stored text that does hold a line break is encoded again, never spliced;
* a page of hundreds of frames lets other tasks run while it is sent, on the
  live read and on a finished job's drain alike.

The texts here are what ``jsonb`` prints for each payload: its separators, its
escapes, and non-ASCII characters as they are.
``tests/integration/storage/test_job_stream_page_text.py`` reads the real thing.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.job_stream_frames import PAYLOADS, assert_one_event_as_before, spec_events

from cloud_agent.api import threads
from cloud_agent.domain.execution import JobStreamState
from cloud_agent.schemas import AgentJobEvent

OWNER = "stream-frames-owner"
RUNNING = JobStreamState("running", None)
FINISHED = JobStreamState("succeeded", None)

#: Texts only ``jsonb`` prints: its key order, and its numbers, which keep a
#: decimal's scale and spell an exponent out.
JSONB_TEXTS = {
    "numbers": '{"k": true, "n": [1, 2.50, 1000, 0, 0.000000001, 12345678901234567890]}',
    "key order": '{"a": 2, "b": 1, "aa": {"z": null, "yy": []}}',
}


def _event(
    *, event_id: int = 1, event_type: str = "message", payload_json: str | None = '{"text": "hi"}'
) -> dict[str, Any]:
    """A stored event as the stream's page returns it."""
    return {
        "id": event_id,
        "job_id": "ajob_1",
        "attempt_id": 7,
        "seq": event_id,
        "event_type": event_type,
        "payload_json": payload_json,
        "created_at": datetime(2026, 12, 4, 4, 15, 8, 123456, tzinfo=UTC),
    }


def _texts() -> list[Any]:
    written = [
        pytest.param(None if payload is None else json.dumps(payload, ensure_ascii=False), id=name)
        for name, payload in PAYLOADS.items()
    ]
    return written + [pytest.param(text, id=name) for name, text in JSONB_TEXTS.items()]


@pytest.mark.parametrize("stored", _texts())
def test_a_frame_is_one_event_carrying_what_the_old_rendering_sent(stored: str | None) -> None:
    event = _event(payload_json=stored)

    frame = threads._sse_frame(event)

    assert_one_event_as_before(frame, event, None if stored is None else json.loads(stored))


@pytest.mark.parametrize(
    "event_type",
    ["evil\nevent: job_finished\ndata: {}\n", "message\r\nid: 9", "message\r", "Message", ""],
)
def test_a_stored_name_outside_the_pattern_is_sent_as_malformed(event_type: str) -> None:
    event = _event(event_type=event_type)

    frame = threads._sse_frame(event)

    assert_one_event_as_before(frame, event, {"text": "hi"}, name="malformed")
    assert json.loads(spec_events(frame)[0].data)["event_type"] == event_type


@pytest.mark.parametrize(
    "stored",
    ['{\n  "text": "a",\r\n  "n": [1,\r2]\n}', '{"text": "a\nb\rc\r\nd"}'],
    ids=["between tokens", "inside a string"],
)
def test_stored_text_holding_a_line_break_is_encoded_again(stored: str) -> None:
    event = _event(payload_json=stored)

    frame = threads._sse_frame(event)

    assert_one_event_as_before(frame, event, json.loads(stored, strict=False))


def test_the_data_carries_the_event_models_fields_in_order() -> None:
    (sent,) = spec_events(threads._sse_frame(_event()))

    assert list(json.loads(sent.data)) == list(AgentJobEvent.model_fields)


class _Request:
    async def is_disconnected(self) -> bool:
        return False


class _Pages:
    """One owned job whose stream reads return a script of pages, then nothing."""

    def __init__(self, *pages: tuple[list[dict[str, Any]], JobStreamState]) -> None:
        self.pages = list(pages)

    async def get_job(self, job_id: str) -> dict[str, Any]:
        return {"id": job_id, "user_id": OWNER, "deleted_at": None}

    async def job_stream_page(
        self, *, job_id: str, user_id: str, after_id: int, limit: int
    ) -> tuple[list[dict[str, Any]], JobStreamState]:
        assert user_id == OWNER
        return self.pages.pop(0) if self.pages else ([], RUNNING)


async def _open(store: _Pages) -> Any:
    response = await threads.stream_agent_job_events(
        job_id="ajob_1",
        request=_Request(),  # type: ignore[arg-type]
        last_event_id=None,
        after=0,
        user={"user_id": OWNER},
        store=SimpleNamespace(conversation_queries=store, execution_queries=store),
        signal=None,
    )
    return response.body_iterator


@pytest.mark.parametrize("finished", [False, True], ids=["live read", "finished job's drain"])
@pytest.mark.parametrize(
    ("size", "count"), [(200, 500), (64 * 1024, 40)], ids=["500 small", "40 of 64 KB"]
)
async def test_other_tasks_run_while_a_long_page_is_sent(
    finished: bool, size: int, count: int
) -> None:
    text = json.dumps({"output": "x" * size})
    page = [_event(event_id=n, payload_json=text) for n in range(1, count + 1)]
    # A finished job's first read finds nothing new; its drain reads the page.
    pages = [([], FINISHED), (page, FINISHED)] if finished else [(page, RUNNING)]
    stream = await _open(_Pages(*pages))
    sent = 0
    seen: list[int] = []

    async def another_task() -> None:
        seen.append(sent)

    task = asyncio.create_task(another_task())
    for _ in range(count):
        assert (await anext(stream)).startswith(f"id: {sent + 1}\n")
        sent += 1
    await task
    await stream.aclose()

    # Nothing in these reads waits, so only the stream's own turns let the task
    # run: within the first batch of frames, and for 64 KB frames before the
    # whole page is out, the batch being bounded by its characters.
    assert seen
    assert seen[0] <= min(threads._FRAMES_PER_BATCH, count - 1)
