"""A turn's frames carry no more of a raw line than the runner keeps of it.

The runner keeps only the last ``STDERR_TAIL_BYTES`` of a turn's raw lines, so
the sandbox manager sends each line's tail, not the whole line, across the
loopback.
"""

from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace

import pytest
from tests.support.sandbox_manager_stand_ins import SharedSupervisor, manager_app

from cloud_agent_host.bounded_output import STDERR_TAIL_BYTES, TextTail, utf8_tail
from cloud_agent_host.manager_api.models import SharedTurnRequest


@pytest.mark.asyncio
async def test_a_turn_frame_carries_no_more_of_a_raw_line_than_the_runner_keeps():
    """A line the runner's tail holds whole is sent as it is; a longer one, only that tail.

    The runner keeps the last ``STDERR_TAIL_BYTES`` of the raw lines, yet each
    frame carried its line whole, up to eight MiB, across the loopback and
    through the runner's parse and encode, to be cut there. A line the tail
    holds is sent byte for byte as before, and a longer one leaves the
    runner's tail as it was, but for the piece of a character the cut split.
    """
    fits = 'fits 界😀 "\\ \n'
    ascii_line = "x" * (3 * STDERR_TAIL_BYTES) + "end"
    # Three bytes a character: the last STDERR_TAIL_BYTES split one.
    wide_line = "界" * STDERR_TAIL_BYTES
    released = threading.Event()

    class LongLines:
        @staticmethod
        def lines():
            for line in (fits, ascii_line, wide_line):
                yield SimpleNamespace(event_type="message", payload={"n": len(line)}, raw_line=line)
            released.wait(10)

    supervisor = SharedSupervisor()
    supervisor.start_turn = lambda *_args, **_kw: LongLines()  # type: ignore[attr-defined]
    supervisor.abort_turn = lambda *_args: released.set()  # type: ignore[attr-defined]
    endpoint = next(
        route.endpoint
        for route in manager_app(supervisor).routes
        if getattr(route, "path", None) == "/shared-sandboxes/{thread_id}/turn"
    )
    response = await endpoint(
        "athr_source", SharedTurnRequest(token="lease", prompt="work", model="model")
    )
    frames: list[str] = []
    try:
        while len(frames) < 3:
            frame = await asyncio.wait_for(anext(response.body_iterator), timeout=5)
            if frame:
                frames.append(frame)
    finally:
        released.set()
        await response.body_iterator.aclose()

    def tail_of(line: str) -> str:
        tail = TextTail()
        tail.append(line)
        return tail.text()

    assert (
        frames[0]
        == json.dumps(
            {
                "kind": "event",
                "event_type": "message",
                "payload": {"n": len(fits)},
                "raw_line": fits,
            },
            separators=(",", ":"),
        )
        + "\n"
    )
    sent_ascii = json.loads(frames[1])["raw_line"]
    assert sent_ascii == ascii_line[-STDERR_TAIL_BYTES:]
    assert tail_of(sent_ascii) == tail_of(ascii_line)
    sent_wide = json.loads(frames[2])["raw_line"]
    assert sent_wide == wide_line[-(STDERR_TAIL_BYTES // 3) :]
    assert tail_of(wide_line) == "\ufffd" + tail_of(sent_wide)


@pytest.mark.parametrize("limit", [0, -1])
@pytest.mark.parametrize("line", ["abc\n", "界😀界", "ab\ud800"])
def test_a_tail_of_no_bytes_keeps_nothing(line, limit):
    """A limit of zero or less keeps nothing of a line, as ``TextTail(limit=0)`` keeps nothing.

    Slicing a line from ``-0`` takes all of it, and from ``1`` all but its
    first character, so a cut made by the limit alone kept some of the line.
    """
    assert utf8_tail(line, limit) == ""
