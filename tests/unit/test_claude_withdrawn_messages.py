"""A Stop takes back the messages that Claude was sent in the turn and has not read.

The records are what 2.1.337 wrote against a local fake model. 2.1.200 answers the same way.
"""

from __future__ import annotations

import json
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
