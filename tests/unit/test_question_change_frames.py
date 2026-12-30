"""The shared-turn stream forwards coalesced native question changes."""

from __future__ import annotations

import json
import threading
import time

from tests.support.sandbox_manager_stand_ins import QuestionlessTurn

from cloud_agent_host import question_change_signals
from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.cli_events.harness_event import HarnessEvent
from cloud_agent_host.manager_api.turns import _TurnStream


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
        def report_question_change(self):
            calls.append(1)
            entered.set()
            assert release.wait(60)

    relay = question_change_signals.QuestionHintRelay(_Control())
    try:
        relay.report_question_change()
        assert entered.wait(30)
        started = time.monotonic()
        for _ in range(5):
            relay.report_question_change()
        assert time.monotonic() - started < 0.5
        assert calls == [1]
        release.set()
        assert _wait_for(lambda: len(calls) == 2)
        time.sleep(0.02)
        assert calls == [1, 1]
        relay.close()
        relay.report_question_change()
        time.sleep(0.02)
        assert len(calls) == 2
    finally:
        release.set()
        relay.close()


def test_hint_relay_hands_a_fenced_hint_to_the_loop():
    class _Fenced:
        def report_question_change(self):
            raise LeaseLost("fenced")

    relay = question_change_signals.QuestionHintRelay(_Fenced())
    try:
        relay.report_question_change()
        assert _wait_for(lambda: relay.lease_lost)
    finally:
        relay.close()


def test_shared_turn_emits_a_question_change_frame_while_native_output_is_silent():
    gate = threading.Event()
    started = threading.Event()

    class Turn(QuestionlessTurn):
        pending = True

        def take_question_change(self) -> bool:
            changed, self.pending = self.pending, False
            return changed

        def lines(self):
            started.set()
            gate.wait(60)
            yield HarnessEvent(event_type="message", payload={"text": "done"}, raw_line="done")

    class Owner:
        def take_reported_checkpoint(self, _thread_id, _turn):
            return None

        def abort_turn(self, _thread_id, _token, _turn):
            gate.set()
            return None

    frames = _TurnStream(Owner(), "thread", "lease", Turn()).frames()
    try:
        frame = json.loads(next(frames))
        assert frame == {"kind": "question_changed"}
        assert started.wait(30)
    finally:
        gate.set()
        frames.close()


def test_failed_hint_clears_inflight_and_close_discards_pending():
    entered = threading.Event()
    release = threading.Event()
    calls = []

    class Control:
        def report_question_change(self):
            calls.append(1)
            if len(calls) == 1:
                raise OSError("temporary network error")
            entered.set()
            assert release.wait(60)

    relay = question_change_signals.QuestionHintRelay(Control())
    try:
        relay.report_question_change()
        assert _wait_for(lambda: not relay._in_flight)
        relay.report_question_change()
        assert entered.wait(30)
        relay.report_question_change()
        relay.close()
        release.set()
        assert _wait_for(lambda: not relay._in_flight)
        assert calls == [1, 1]
    finally:
        release.set()
        relay.close()
