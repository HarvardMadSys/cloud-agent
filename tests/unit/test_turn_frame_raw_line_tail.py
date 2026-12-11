"""A turn's frames carry no more of a raw line than the runner keeps of it.

The runner keeps only the last ``STDERR_TAIL_BYTES`` of a turn's raw lines, so
the sandbox manager sends each line's tail, not the whole line, across the
loopback. A turn's stderr and the reason it failed are sent as they were kept,
uncut: the runner masks them before it cuts them.
"""

from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace

import pytest
from tests.support.sandbox_manager_stand_ins import SharedSupervisor, manager_app
from tests.unit.test_secret_redaction import STRADDLED, held_pieces

from cloud_agent_host.bounded_output import STDERR_TAIL_BYTES, TextTail, utf8_tail
from cloud_agent_host.drivers import TurnResult
from cloud_agent_host.manager_api import turns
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


@pytest.mark.parametrize("failure", [None, "the turn failed: "])
def test_a_turns_last_frame_carries_its_stderr_and_reason_uncut(failure):
    """Cut here, before the runner masks them, a value at the cut kept a piece of itself.

    The stderr is the end the process kept (``STDERR_TAIL_BYTES``) and the
    reason is the error's own text; the runner keeps the end of the one and
    the start of the other once it has masked them.
    """
    stderr = "z" * 100 + STRADDLED + "y" * (4000 - 12)
    prefix = failure or ""
    reason = f"{prefix}{'x' * (1000 - 12 - len(prefix))}{STRADDLED}{'z' * 100}"
    assert held_pieces(stderr[-4000:]) and held_pieces(reason[:1000])

    class Turn:
        @staticmethod
        def lines():
            return iter(())

        @staticmethod
        def wait():
            if failure:
                raise RuntimeError(reason)
            return TurnResult(status="failed", final_output="", exit_code=1)

        @staticmethod
        def stderr_text():
            return stderr

    owner = SimpleNamespace(
        take_reported_checkpoint=lambda *_args: None,
        complete_turn=lambda *_args: None,
        abort_turn=lambda *_args: None,
    )
    frames = turns._turn_frames(owner, "athr_source", "lease", Turn(), turns._TurnBoundary())  # type: ignore[arg-type]
    (last,) = [json.loads(frame) for frame in frames if frame]
    if failure:
        assert (last["kind"], last["detail"]) == ("error", reason)
    else:
        assert (last["kind"], last["stderr"]) == ("result", stderr)
