"""A turn that ends without its CLI's own end still gives the login that the CLI refreshed."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from tests.unit.test_agent_runner import _run_shared_boundary_case
from tests.unit.test_sign_in_wait import _ON_A_PLAN

from cloud_agent_host.turn import shared_live_attempt, turn_stream
from cloud_agent_shared.kept_logins import encode_login, login_digest

_REFRESHED = b'{"tokens": {"refresh_token": "refreshed-in-this-turn"}}\n'
_COPY = {
    "changed": True,
    "content": encode_login(_REFRESHED),
    "digest": login_digest(_REFRESHED),
    "base": "a" * 64,
    "signed_in_at": None,
    "marker": "a" * 64,
}


def _end(
    monkeypatch,
    exit_code: int,
    *,
    capture: Any = None,
    upload: Any = None,
    clients: dict[str, Any] | None = None,
) -> Any:
    """Run a turn to ``exit_code`` with no result of the CLI's own; its clients and its end."""
    stopped = exit_code == 130
    outcome = turn_stream._TurnOutcome(exit_code, "", [], None, None)
    monkeypatch.setattr(shared_live_attempt, "require_residency_connection", lambda *_: None)

    def configure(control: Any, supervisor: Any, finish: Any) -> None:
        if clients is not None:
            clients.update(control=control, finish=finish)

        def stream(**_kwargs: Any) -> turn_stream._TurnOutcome:
            heart.cancel_requested = stopped
            return outcome

        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stream)
        supervisor.capture_kept_login.side_effect = capture or [_COPY]
        control.keep_subscription_login.side_effect = upload or [True]

    heart = SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=90)
    _result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "codex", configure=configure, heart=heart, job_changes=_ON_A_PLAN
    )
    return control, supervisor, finish


@pytest.mark.parametrize(
    ("exit_code", "state", "limit"),
    [(124, "failed", 5.0), (130, "cancelled", 2.0), (137, "failed", 5.0)],
    ids=["time-limit", "stop", "cli-died"],
)
def test_the_login_is_given_before_the_chat_is_let_go(monkeypatch, exit_code, state, limit) -> None:
    control, supervisor, finish = _end(monkeypatch, exit_code)
    given = control.keep_subscription_login.call_args.kwargs
    assert given["content"] == _COPY["content"]
    assert given["base_digest"] == _COPY["base"]
    # The sandbox manager hands it out only to the turn that still holds the chat.
    steps = [call[0] for call in supervisor.mock_calls]
    assert steps.index("mark_kept_login") < steps.index("abandon_shared")
    marked = supervisor.mark_kept_login.call_args.kwargs
    assert (marked["digest"], marked["over"]) == (_COPY["digest"], _COPY["marker"])
    for call in (
        supervisor.capture_kept_login,
        control.keep_subscription_login,
        supervisor.mark_kept_login,
    ):
        assert 0 < call.call_args.kwargs["timeout_s"] <= limit
    assert finish.call_args.args[0] == state


def test_a_stopped_turn_stays_running_while_it_gives_the_login(monkeypatch) -> None:
    """So the page shows it stopping from the Stop on, and the owner's next message waits."""
    seen: list[tuple[bool, bool]] = []
    clients: dict[str, Any] = {}

    def capture(*_args: Any, **_options: Any) -> dict[str, Any]:
        seen.append((clients["control"].abandon_chat_sandbox.called, clients["finish"].called))
        return _COPY

    control, _supervisor, finish = _end(monkeypatch, 130, capture=capture, clients=clients)
    assert seen == [(False, False)]
    assert control.abandon_chat_sandbox.called
    assert [call.args[0] for call in finish.call_args_list] == ["cancelled"]


@pytest.mark.parametrize(
    "fault",
    [
        {"capture": httpx.ReadTimeout("no answer")},
        {"upload": httpx.ConnectError("not reached")},
        {"upload": shared_live_attempt.LeaseLost("the lease is gone")},
    ],
    ids=["capture", "upload", "lease"],
)
def test_a_login_that_cannot_be_given_changes_no_end(monkeypatch, fault) -> None:
    _control, supervisor, finish = _end(monkeypatch, 130, **fault)
    assert supervisor.abandon_shared.called
    assert finish.call_args.args[0] == "cancelled"
