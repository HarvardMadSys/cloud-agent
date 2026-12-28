"""Supervisor ownership stays available while answer transport is blocked."""

from __future__ import annotations

import threading

from tests.unit.test_shared_session_supervisor import _pending_question, _question_activation

from cloud_agent_host.drivers import InputOutcome


def test_native_answer_delivery_releases_owner_fence_during_transport_io(monkeypatch):
    manager, supervisor, lease = _question_activation()
    turn = supervisor.start_turn(
        "athr_source", lease.token, prompt="work", model="glm-5.1", reasoning_effort=None
    )
    turn.questions = [_pending_question()]
    entered = threading.Event()
    release = threading.Event()
    stop_started = threading.Event()
    outcomes: list[InputOutcome] = []
    errors: list[BaseException] = []

    def reply(claim):
        entered.set()
        assert release.wait(timeout=60)
        return InputOutcome(True)

    monkeypatch.setattr(turn, "deliver_question_answer", reply)

    def answer():
        try:
            outcomes.append(
                supervisor.answer_question(
                    "athr_source",
                    owner="attempt:1",
                    request_id="native-request",
                    answers={},
                    reject=True,
                )
            )
        except BaseException as exc:
            errors.append(exc)

    def expire():
        stop_started.set()
        try:
            supervisor.stop_if_idle("athr_source", generation=1, reason="orphaned_attempt")
        except BaseException as exc:
            errors.append(exc)

    answering = threading.Thread(target=answer)
    stopping = threading.Thread(target=expire)
    answering.start()
    try:
        assert entered.wait(timeout=30)
        stopping.start()
        assert stop_started.wait(timeout=30)
        stopping.join(timeout=30)
        assert not stopping.is_alive()
        # Docker's stop, and the network's release after the final archive.
        assert manager.stop_count == 2
    finally:
        release.set()
        answering.join(timeout=30)
        if stopping.ident is not None:
            stopping.join(timeout=30)
    assert not answering.is_alive() and not stopping.is_alive()
    assert errors == []
    assert outcomes == [InputOutcome(True)]
    assert manager.stop_count == 2
    assert supervisor.pending_questions("athr_source", owner="attempt:1") == []
    assert supervisor.answer_question(
        "athr_source", owner="attempt:1", request_id="native-request", answers={}
    ) == InputOutcome(False, "turn_ended")
