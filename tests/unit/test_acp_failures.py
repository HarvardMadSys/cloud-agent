"""What the owner reads when a turn of Grok Build or Antigravity fails.

The lines are those of the pinned binaries (Grok Build 1.0.92, Antigravity 1.5.25) with a vendor
that refuses the model request.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.unit import test_acp_antigravity as antigravity, test_acp_session as grok
from tests.unit.test_acp_session import (
    _AcpProcess,
    _answer,
    _initialized,
    _shown,
    _text,
    _update,
)

from cloud_agent_host.cli_events.normalized_event import ERROR, MESSAGE
from cloud_agent_host.drivers import DriverError, TurnInput, TurnResult
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_shared.subscriptions import SIGN_IN_REQUIRED

if TYPE_CHECKING:
    from cloud_agent_host.cli_events.harness_event import HarnessEvent

_DONE = _answer("prompt-3", {"stopReason": "end_turn"})
_FAILED = "\n\N{WARNING SIGN} agent executor error: generating and executing: "
_NETWORK = "There was a network issue connecting to the server, please try again."


def _run(session, model: str) -> tuple[TurnResult, list[HarnessEvent]]:
    turn = session.start_turn(TurnInput(prompt="hi", model=model))
    events = _shown(list(turn.iter_events()))
    return turn.wait(), events


def _grok(tmp_path, error: dict) -> tuple[TurnResult, list[str]]:
    process = _AcpProcess(*grok._opened(), _answer("prompt-3", error=error))
    result, events = _run(grok._session(process, tmp_path)[0], grok._MODEL)
    return result, [event.payload["text"] for event in events if event.event_type == ERROR]


def _antigravity(tmp_path, *lines: dict) -> tuple[TurnResult, list[tuple[str, str]]]:
    process = _AcpProcess(
        *antigravity._opened(),
        *lines,
    )
    result, events = _run(antigravity._session(process, tmp_path)[0], antigravity._MODEL)
    return result, [
        (event.event_type, event.payload["text"])
        for event in events
        if event.event_type in (ERROR, MESSAGE)
    ]


def _chunk(text: str) -> dict:
    return _update("agent_message_chunk", content=_text(text))


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (
            {
                "message": "API error (status 403 Forbidden): x: Your plan lacks grok-4.6\n\n"
                "  Model: grok-4.6\n  URL: https://cli-chat-proxy.grok.com/v1/responses",
                "http_status": 403,
            },
            "API error (status 403 Forbidden): x: Your plan lacks grok-4.6",
        ),
        ("the prompt is too long", "the prompt is too long"),
        (
            {"message": "error sending request for url (https://cli-chat-proxy.grok.com/v1/x)"},
            "error sending request",
        ),
        # Nothing readable: the error's own message stands.
        ({"token": "xai-secret"}, "Internal error"),
        ({"message": "  "}, "Internal error"),
        (None, "Internal error"),
    ],
)
def test_a_failed_grok_turn_names_the_reason(tmp_path, data, reason) -> None:
    error = {"code": -32603, "message": "Internal error", "data": data}

    result, errors = _grok(tmp_path, error)

    assert result.status == "failed"
    assert errors == [f"Grok Build could not run the turn: {reason}"]


def test_a_login_grok_can_no_longer_use_asks_for_a_sign_in(tmp_path) -> None:
    data = {
        "message": "Unauthorized (401) from https://cli-chat-proxy.grok.com",
        "http_status": 401,
    }
    error = {"code": -32603, "message": "Internal error", "data": data}

    _, (shown,) = _grok(tmp_path, error)

    assert shown.endswith(f"({SIGN_IN_REQUIRED})")
    process = _AcpProcess(_initialized(), _answer("session-new-2", error=error))
    with pytest.raises(SubscriptionSignInRequired):
        grok._session(process, tmp_path)[0].start_turn(TurnInput(prompt="hi", model=grok._MODEL))


def test_a_refused_grok_session_names_the_reason(tmp_path) -> None:
    error = {"code": -32603, "message": "Path not found.", "data": "no such session on disk"}
    process = _AcpProcess(_initialized(), _answer("session-new-2", error=error))

    with pytest.raises(DriverError, match="refused session/new: no such session on disk"):
        grok._session(process, tmp_path)[0].start_turn(TurnInput(prompt="hi", model=grok._MODEL))


@pytest.mark.parametrize(
    ("notice", "reason"),
    [
        (
            "Error 403, Message: Quota exceeded, Status: PERMISSION_DENIED, Details: []\n",
            "Quota exceeded (403 PERMISSION_DENIED)",
        ),
        # A page from a server before the vendor's own.
        (
            "Error 502, Message: <html><head><style>\nbody{margin:0}\n</style>\n"
            "<title>Try later</title></head>\n<body>\n"
            "<h1>Bad Gateway</h1></body></html>, Status: 502 Bad Gateway, Details: []\n",
            "Try later (502 Bad Gateway)",
        ),
        (
            "Error 502, Message: <html>\r\n<h1>Oops</h1></html>, "
            "Status: 502 Bad Gateway, Details: []\n",
            "502 Bad Gateway",
        ),
        (
            'Error 502, Message: {\n  "detail": "x"\n}, Status: 502 Bad Gateway, Details: []\n',
            "502 Bad Gateway",
        ),
        (
            "A response attempt was blocked by content safety filters\n"
            "Output retries exhausted after 4 attempts\n",
            "A response attempt was blocked by content safety filters\n"
            "Output retries exhausted after 4 attempts",
        ),
    ],
)
def test_a_failed_antigravity_turn_is_failed_and_names_the_reason(tmp_path, notice, reason) -> None:
    result, shown = _antigravity(tmp_path, _chunk("Working"), _chunk(_FAILED + notice), _DONE)

    assert (result.status, result.native_turn_settled) == ("failed", True)
    # What it answered before stands, without the notice.
    assert shown == [
        (MESSAGE, "Working"),
        (ERROR, f"Antigravity could not run the turn: {reason}"),
    ]


def test_an_antigravity_turn_that_lost_the_network_is_failed(tmp_path) -> None:
    notice = _chunk(f"\n\N{WARNING SIGN} {_NETWORK}\n")

    result, shown = _antigravity(tmp_path, notice, _DONE)

    assert (result.status, result.final_output) == ("failed", "")
    assert shown == [(ERROR, f"Antigravity could not run the turn: {_NETWORK}")]


@pytest.mark.parametrize("status", ["UNAUTHENTICATED", "401 Unauthorized"])
def test_a_login_antigravity_can_no_longer_use_asks_for_a_sign_in(tmp_path, status) -> None:
    refused = f"Error 401, Message: expired, Status: {status}, Details: []\n"

    result, ((kind, text),) = _antigravity(tmp_path, _chunk(_FAILED + refused), _DONE)

    assert (result.status, kind) == ("failed", ERROR)
    assert text.endswith(f"({SIGN_IN_REQUIRED})")


@pytest.mark.parametrize(
    "last",
    [
        f"The log ends with:\n\N{WARNING SIGN} {_NETWORK}\n",
        f"\n\N{WARNING SIGN} {_NETWORK} That line is from the log.\n",
        "\n\N{WARNING SIGN} Restart the server.\n",
    ],
)
def test_an_answer_that_ends_with_a_warning_is_an_answer(tmp_path, last) -> None:
    result, shown = _antigravity(tmp_path, _chunk(last), _DONE)

    assert (result.status, shown) == ("completed", [(MESSAGE, last)])


@pytest.mark.parametrize(
    "after",
    [
        [_chunk(" is what the log says.")],
        [_update("tool_call", toolCallId="t1", title="ls", kind="execute", status="completed")],
    ],
    ids=["more text", "a tool call"],
)
def test_an_answer_that_quotes_the_notice_and_goes_on_is_an_answer(tmp_path, after) -> None:
    result, shown = _antigravity(tmp_path, _chunk("Found:"), _chunk(_FAILED + "x"), *after, _DONE)

    assert result.status == "completed"
    assert {kind for kind, _ in shown} == {MESSAGE}
    assert shown[0][1].startswith(f"Found:{_FAILED}x")
