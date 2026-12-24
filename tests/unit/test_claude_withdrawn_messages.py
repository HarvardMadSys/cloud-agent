"""A Stop takes back the messages that Claude was sent in the turn and has not read.

The records are what 2.1.337 wrote against a local fake model. 2.1.200 answers the same way.
"""

from __future__ import annotations

import json
import time
from typing import Any

from tests.unit.test_claude_turn_settlement import (
    _INIT,
    _INTERRUPTED,
    _RESULT,
    _Background,
    _call,
    _read,
    _say,
    _settled,
    _tool_result,
    _turn,
    resident,  # noqa: F401  (a fixture)
)

from cloud_agent_host.runtimes.claude import session as claude_session


def _stopped_with_messages(resident, *texts: str) -> tuple[Any, list[Any], list[str]]:  # noqa: F811
    """A turn sent ``texts`` while its tool ran, then stopped: it, its events, their ids."""
    turn = _turn(resident, "build it")
    resident.process.emit(_INIT, _read("build it"), _call("toolu_1", "make"))
    events = turn.iter_events()
    seen = [next(event for event in events if event.event_type == "tool_use")]
    for number, text in enumerate(texts):
        assert turn.inject(text, message_id=f"apmsg_{number}").accepted
    ids = [json.loads(line)["uuid"] for line in resident.process.sent[-len(texts) :]]
    turn.interrupt()
    reading = _Background(lambda: seen.extend(events))
    return reading, seen, ids


def _withdrawal(sent_as: str, given_back: bool) -> dict[str, Any]:
    receipt = {"cancelled": given_back, "message_uuid": sent_as}
    response = {"subtype": "success", "request_id": f"withdraw-{sent_as}", "response": receipt}
    return {"type": "control_response", "response": response}


_STOPPED = (_tool_result("toolu_1", "rejected"), {**_RESULT, "is_error": True})


def _taken(seen: list[Any]) -> list[str]:
    return [event.payload["text"] for event in seen if event.event_type == "user_message"]


def test_a_stop_withdraws_what_claude_has_not_read(resident, monkeypatch):  # noqa: F811
    """Left with Claude, each opened a turn that stayed in the history and moved every fork."""
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_START_S", 0.0)
    reading, seen, ids = _stopped_with_messages(resident, "also test it", "and commit")

    requests = [json.loads(line) for line in resident.process.sent[-3:]]
    assert [request["request"] for request in requests] == [
        {"subtype": "cancel_async_message", "message_uuid": ids[0]},
        {"subtype": "cancel_async_message", "message_uuid": ids[1]},
        {"subtype": "interrupt"},
    ]
    resident.process.emit(*(_withdrawal(sent_as, True) for sent_as in ids), _INTERRUPTED, *_STOPPED)
    reading.result()

    assert _taken(seen) == [], "the queue sends them as the next turns"
    assert seen[-1].payload["status"] == "cancelled"
    assert not resident.session.retire_after_turn, "the process waited for a turn of their own"
    turn = _turn(resident, "also test it")
    resident.process.emit(_INIT, _read("also test it"), _say("Tested."), _RESULT)
    assert _settled(turn).final_output == "Tested."


def test_a_message_claude_had_read_is_not_sent_again(resident):  # noqa: F811
    """It refuses the withdrawal, and its replay says that the message is in the conversation."""
    reading, seen, (sent_as,) = _stopped_with_messages(resident, "also test it")
    resident.process.emit(
        _withdrawal(sent_as, False),
        {**_read("also test it"), "uuid": sent_as},
        _INTERRUPTED,
        *_STOPPED,
    )
    reading.result()

    assert _taken(seen) == ["also test it"]
    assert not resident.session.retire_after_turn


def test_the_result_may_come_before_the_message_is_given_back(resident):  # noqa: F811
    """The turn has settled by then. A turn for the message was awaited a minute in vain, and
    the process then ended with the commands in its background."""
    reading, seen, (sent_as,) = _stopped_with_messages(resident, "also test it")
    resident.process.emit(*_STOPPED, _withdrawal(sent_as, True), _INTERRUPTED)
    reading.result()

    assert _taken(seen) == []
    assert not resident.session.retire_after_turn
    turn = _turn(resident, "also test it")
    resident.process.emit(_INIT, _read("also test it"), _say("Tested."), _RESULT)
    assert _settled(turn).final_output == "Tested."


def test_after_the_result_one_message_is_given_back_and_one_is_answered(resident):  # noqa: F811
    """The answer to a withdrawal does not stand for the interrupt's, which follows here."""
    reading, seen, ids = _stopped_with_messages(resident, "also test it", "and commit")
    own_turn = (_INIT, {**_read("and commit"), "uuid": ids[1]}, {**_RESULT, "is_error": True})
    resident.process.emit(
        *_STOPPED, _withdrawal(ids[0], True), _withdrawal(ids[1], False), *own_turn, _INTERRUPTED
    )
    reading.result()

    assert _taken(seen) == ["and commit"]
    assert not resident.session.retire_after_turn
    resident.process.emit(_INIT)
    assert json.loads(resident.session.next_line(1)) == _INIT, "a line of the Stop was left"


def test_a_withdrawal_without_an_answer_holds_the_stop_only_briefly(resident, monkeypatch):  # noqa: F811
    """No turn has begun, so it gets the time in which one begins, and not that of a whole one."""
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_START_S", 0.2)
    stopped = time.monotonic()
    reading, seen, _ids = _stopped_with_messages(resident, "also test it")
    resident.process.emit(*_STOPPED, _INTERRUPTED)
    reading.result()

    assert time.monotonic() - stopped < 2
    assert seen[-1].payload["status"] == "cancelled"
    assert resident.session.retire_after_turn, "a turn for the message may still come"


def test_a_turn_that_prompt_hooks_hold_back_is_waited_for(resident, monkeypatch):  # noqa: F811
    """Claude says at once that it has started on the message, and runs the hooks before
    ``init``. Given up, the process would end with the commands in its background."""
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_START_S", 0.2)
    reading, _seen, (sent_as,) = _stopped_with_messages(resident, "also test it")
    started = {"type": "command_lifecycle", "command_uuid": sent_as, "state": "started"}
    resident.process.emit(*_STOPPED, _withdrawal(sent_as, False), started, _INTERRUPTED)
    assert reading.still_running()
    time.sleep(0.3)
    resident.process.emit(
        _INIT, {**_read("also test it"), "uuid": sent_as}, {**_RESULT, "is_error": True}
    )
    reading.result()

    assert not resident.session.retire_after_turn


def test_a_stop_ends_the_turn_claude_had_begun_for_a_message(resident):  # noqa: F811
    """The message is in the conversation: sent again by the queue, Claude would hold it twice."""
    reading, seen, (sent_as,) = _stopped_with_messages(resident, "also test it")
    resident.process.emit(
        _tool_result("toolu_1", "built"),
        _RESULT,
        _INIT,
        {**_read("also test it"), "uuid": sent_as},
        _withdrawal(sent_as, False),
        _INTERRUPTED,
        {**_RESULT, "is_error": True},
    )
    reading.result()

    assert _taken(seen) == ["also test it"]
    assert seen[-1].payload["status"] == "cancelled"
    assert not resident.session.retire_after_turn


def test_a_message_given_back_is_not_taken_with_another_that_holds_its_text(resident):  # noqa: F811
    """The replay's text holds both, but only one was read: the other is still to be sent."""
    reading, seen, ids = _stopped_with_messages(resident, "test", "also test ")
    resident.process.emit(
        *_STOPPED,
        _withdrawal(ids[0], True),
        _withdrawal(ids[1], False),
        _INIT,
        {**_read("also test"), "uuid": ids[1]},
        {**_RESULT, "is_error": True},
        _INTERRUPTED,
    )
    reading.result()

    assert _taken(seen) == ["also test "]
    assert not resident.session.retire_after_turn


def test_a_message_whose_ends_claude_trims_is_known_by_its_id(resident):  # noqa: F811
    turn = _turn(resident, "build it")
    resident.process.emit(_INIT, _read("build it"), _call("toolu_1", "make"))
    events = turn.iter_events()
    next(event for event in events if event.event_type == "tool_use")
    assert turn.inject("\ufeffalso test it ", message_id="apmsg_1").accepted
    sent_as = json.loads(resident.process.sent[-1])["uuid"]
    resident.process.emit(
        _tool_result("toolu_1", "built"),
        {**_read("also test it"), "uuid": sent_as},
        _say("Built and tested."),
        _RESULT,
    )

    assert _taken(list(events)) == ["\ufeffalso test it "]
