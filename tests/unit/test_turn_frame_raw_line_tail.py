"""What a turn's last frame tells the runner of what its CLI printed."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.sandbox_manager_stand_ins import QuestionlessTurn
from tests.unit.test_secret_redaction import STRADDLED, held_pieces
from tests.unit.test_turn_stream_endings import _relay

from cloud_agent_host.bounded_output import STDERR_TAIL_BYTES, utf8_tail
from cloud_agent_host.cli_events.harness_event import LINE, HarnessEvent
from cloud_agent_host.drivers import TurnResult
from cloud_agent_host.manager_api import turns


class _FailedTurn(QuestionlessTurn):
    """A turn that ends in a failure its CLI gave no reason for."""

    def __init__(self, *events: HarnessEvent) -> None:
        self._events = events

    def lines(self):
        return iter(self._events)

    @staticmethod
    def wait():
        return TurnResult(status="failed", final_output="", exit_code=1)

    @staticmethod
    def stderr_text():
        return ""


def _frames(turn: QuestionlessTurn) -> list[dict[str, Any]]:
    """Each frame the runner receives of ``turn``."""
    owner = SimpleNamespace(
        take_reported_checkpoint=lambda *_args: None,
        complete_turn=lambda *_args: None,
        abort_turn=lambda *_args: None,
    )
    stream = turns._TurnStream(owner, "athr_source", "lease", turn)  # type: ignore[arg-type]
    return [json.loads(frame) for frame in stream.frames() if frame]


def test_a_line_without_an_event_takes_no_frame_and_still_ends_the_failure():
    """A streamed answer prints hundreds of such lines, and only the last ones are ever read."""
    printed = [f"line {number}\n" for number in range(200)]
    events = [HarnessEvent(LINE, raw_line=line) for line in printed]
    events[100] = HarnessEvent("message", {"text": "hi"}, raw_line=printed[100])

    frames = _frames(_FailedTurn(*events))

    assert [frame["kind"] for frame in frames] == ["event", "result"]
    assert datetime.fromisoformat(frames[0].pop("occurred_at")).tzinfo is not None
    assert frames[0] == {"kind": "event", "event_type": "message", "payload": {"text": "hi"}}
    assert _relay(frames).tail == "".join(printed)


@pytest.mark.parametrize(
    ("printed", "kept"),
    [
        (["first\n", 'fits 界😀 "\\ \n'], 'first\nfits 界😀 "\\ \n'),
        (["x" * (3 * STDERR_TAIL_BYTES), "end"], "x" * (STDERR_TAIL_BYTES - 3) + "end"),
        # Three bytes a character: the last STDERR_TAIL_BYTES split one.
        (["界" * STDERR_TAIL_BYTES], "\ufffd" + "界" * (STDERR_TAIL_BYTES // 3)),
    ],
    ids=["whole", "cut", "cut-in-a-character"],
)
def test_a_turns_last_frame_carries_the_end_of_its_raw_lines(printed, kept):
    *_, last = _frames(_FailedTurn(*(HarnessEvent("raw", raw_line=line) for line in printed)))

    assert last["raw_tail"] == kept


@pytest.mark.parametrize(
    ("limit", "kept"), [(10, "界😀界"), (9, "😀界"), (7, "😀界"), (6, "界"), (0, ""), (-1, "")]
)
def test_a_text_is_cut_between_characters(limit, kept):
    """A limit of zero or less keeps nothing, as ``TextTail(limit=0)`` keeps nothing."""
    assert utf8_tail("界😀界", limit) == kept


@pytest.mark.parametrize("failure", [None, "the turn failed: "])
def test_a_turns_last_frame_carries_its_stderr_and_reason_uncut(failure):
    """Cut here, before the runner masks them, a value at the cut kept a piece of itself."""
    stderr = "z" * 100 + STRADDLED + "y" * (4000 - 12)
    prefix = failure or ""
    reason = f"{prefix}{'x' * (1000 - 12 - len(prefix))}{STRADDLED}{'z' * 100}"
    assert held_pieces(stderr[-4000:]) and held_pieces(reason[:1000])

    class Turn(QuestionlessTurn):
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

    (last,) = _frames(Turn())
    if failure:
        assert (last["kind"], last["detail"]) == ("error", reason)
    else:
        assert (last["kind"], last["stderr"]) == ("result", stderr)
