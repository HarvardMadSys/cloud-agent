"""The shared-turn stream forwards coalesced native question changes."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

from cloud_agent_host import question_change_signals
from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.manager_api.turns import _turn_frames, _TurnBoundary


def _wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def test_hint_relay_posts_off_the_frame_loop_and_coalesces_changes():
    entered = threading.Event()
    release = threading.Event()
    calls = []

    class _Control:
        def report_question_change(self, job_id):
            calls.append(job_id)
            entered.set()
            assert release.wait(2)

    relay = question_change_signals.QuestionHintRelay(_Control(), "ajob_1")
    try:
        relay.report_question_change("ajob_1")
        assert entered.wait(2)
        started = time.monotonic()
        for _ in range(5):
            relay.report_question_change("ajob_1")
        assert time.monotonic() - started < 0.5
        assert calls == ["ajob_1"]
        release.set()
        assert _wait_for(lambda: len(calls) == 2)
        time.sleep(0.02)
        assert calls == ["ajob_1", "ajob_1"]
        relay.close()
        relay.report_question_change("ajob_1")
        time.sleep(0.02)
        assert len(calls) == 2
    finally:
        release.set()
        relay.close()


def test_hint_relay_hands_a_fenced_hint_to_the_loop():
    class _Fenced:
        def report_question_change(self, _job_id):
            raise LeaseLost("fenced")

    relay = question_change_signals.QuestionHintRelay(_Fenced(), "ajob_1")
    try:
        relay.report_question_change("ajob_1")
        assert _wait_for(lambda: relay.lease_lost)
    finally:
        relay.close()


def test_shared_turn_emits_a_question_change_frame_while_native_output_is_silent():
    gate = threading.Event()
    started = threading.Event()

    class Turn:
        pending = True

        def take_question_change(self) -> bool:
            changed, self.pending = self.pending, False
            return changed

        def lines(self):
            started.set()
            gate.wait(2)
            yield SimpleNamespace(event_type="message", payload={"text": "done"}, raw_line="done")

    class Owner:
        def take_reported_checkpoint(self, _thread_id, _turn):
            return None

        def abort_turn(self, _thread_id, _token, _turn):
            gate.set()
            return None

    frames = _turn_frames(Owner(), "thread", "lease", Turn(), _TurnBoundary())
    try:
        frame = json.loads(next(frames))
        assert frame == {"kind": "question_changed"}
        assert started.wait(1)
    finally:
        gate.set()
        frames.close()


def test_failed_hint_clears_inflight_and_close_discards_pending():
    entered = threading.Event()
    release = threading.Event()
    calls = []

    class Control:
        def report_question_change(self, job_id):
            calls.append(job_id)
            if len(calls) == 1:
                raise OSError("temporary network error")
            entered.set()
            assert release.wait(2)

    relay = question_change_signals.QuestionHintRelay(Control(), "ajob_1")
    try:
        relay.report_question_change("ajob_1")
        assert _wait_for(lambda: not relay._in_flight)
        relay.report_question_change("ajob_1")
        assert entered.wait(2)
        relay.report_question_change("ajob_1")
        relay.close()
        release.set()
        assert _wait_for(lambda: not relay._in_flight)
        assert calls == ["ajob_1", "ajob_1"]
    finally:
        release.set()
        relay.close()
