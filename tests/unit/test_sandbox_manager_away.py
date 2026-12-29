"""A message claimed by a host whose sandbox manager is restarting, stopping or gone."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.runner_fakes import lease_heart
from tests.unit.test_agent_runner import _JOB, _run_shared_boundary_case
from tests.unit.test_runner_host_service import _queue, _serve, _SettingsSandboxManager, service
from tests.unit.test_runner_restore_handback import _restoring_turn
from tests.unit.test_shared_session_supervisor import _launch, _Manager, _members, _spec

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_host.service import host_service
from cloud_agent_host.session_lifecycle import (
    MANAGER_NOT_READY,
    MANAGER_STOPPING,
    ActivationUnknown,
    SessionLeaseLost,
)
from cloud_agent_host.turn import run_failure, shared_live_attempt, turn_child
from cloud_agent_host.turn.startup_requests import (
    CONTROL_PLANE_UNAVAILABLE,
    UNSERVED_LIMIT_S,
    HandBack,
    fails_instead,
)
from cloud_agent_shared.contract.manager_members import ACTIVATION_UNKNOWN, TRANSITION

__all__ = ["service"]


def _lost(cause: Exception, **facts: Any) -> SandboxManagerError:
    """The client's error for a request that ``cause`` ended."""
    error = SandboxManagerError(503, "sandbox manager is unavailable", **facts)
    error.__cause__ = cause
    return error


_REFUSED = _lost(httpx.ConnectError("connection refused"))
_FORGOTTEN = SandboxManagerError(
    409,
    "shared member activation lease is stale",
    conflict=ACTIVATION_UNKNOWN.code,
    owner_readable=True,
)
_SLOW = _lost(httpx.ReadTimeout("no answer"), timed_out=True)


def _turn(monkeypatch: pytest.MonkeyPatch, error: Exception, *, ready: bool, **job: Any) -> Any:
    """Send a message whose preparation ends in ``error``; ``ready`` is the manager's answer then."""

    def configure(_control: Any, supervisor: Any, _finish: Any) -> None:
        supervisor.ready.return_value = ready
        monkeypatch.setattr(shared_live_attempt, "_resident_base_ready", Mock(side_effect=error))

    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, job_changes=job
    )
    return SimpleNamespace(result=result, control=control, finish=finish)


@pytest.mark.parametrize(
    ("error", "ready"),
    [
        pytest.param(_REFUSED, True, id="refused"),
        pytest.param(httpx.ReadError("connection reset"), True, id="broken"),
        pytest.param(SandboxManagerError(503, MANAGER_NOT_READY), True, id="just-started"),
        pytest.param(SandboxManagerError(503, MANAGER_STOPPING), True, id="stopping"),
        pytest.param(_FORGOTTEN, True, id="restarted-since"),
        pytest.param(_SLOW, False, id="silent"),
        pytest.param(SandboxError("docker is not running"), False, id="docker-too"),
    ],
)
def test_a_message_goes_back_when_the_sandbox_manager_was_away(monkeypatch, error, ready):
    """Nothing has run, and "failed" would be final."""
    turn = _turn(monkeypatch, error, ready=ready)

    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    turn.control.release_turn.assert_called_once_with(
        "sandbox_manager_unavailable", retry_after_s=30
    )
    turn.finish.assert_not_called()
    assert turn.result == 0


@pytest.mark.parametrize(
    "error", [_SLOW, SandboxManagerError(503, "driver failed"), SandboxError("no such image")]
)
def test_a_failure_beside_a_sandbox_manager_that_answers_is_the_turns_own(monkeypatch, error):
    turn = _turn(monkeypatch, error, ready=True)

    turn.control.release_turn.assert_not_called()
    turn.finish.assert_called_once()


def test_a_reason_written_for_the_owner_is_kept(monkeypatch):
    refused = SandboxManagerError(422, "sign in to Claude first", owner_readable=True)

    turn = _turn(monkeypatch, refused, ready=False)

    assert turn.finish.call_args.args[:2] == ("failed", "sign in to Claude first")


@pytest.mark.parametrize(
    ("answers", "unasked"),
    [
        pytest.param([_REFUSED], True, id="refused"),
        pytest.param([_lost(httpx.ReadError("connection reset"))], False, id="broken"),
        pytest.param([_SLOW], False, id="silent"),
        pytest.param([SandboxManagerError(503, MANAGER_NOT_READY)], False, id="just-started"),
        pytest.param(
            [SandboxManagerError(409, "busy", refusal=TRANSITION), _REFUSED],
            False,
            id="heard-once",
        ),
    ],
)
def test_only_a_refused_connection_leaves_the_start_unasked_for(monkeypatch, answers, unasked):
    """The control plane then takes its count of the start back."""

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        reserve = control.reserve_chat_sandbox.side_effect
        control.reserve_chat_sandbox.side_effect = lambda seed: {**reserve(seed), "start_seq": 7}
        supervisor.ready.return_value = False
        supervisor.acquire_shared.side_effect = answers

    _result, control, _supervisor, _finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    said = control.abandon_chat_sandbox.call_args.kwargs
    assert said["unused_start_seq"] == (7 if unasked else None)
    assert said["lost"] is False


@pytest.mark.parametrize(("error", "ready"), [(_REFUSED, False), (_FORGOTTEN, True)])
def test_a_message_that_never_finds_its_sandbox_manager_fails_in_the_end(monkeypatch, error, ready):
    turn = _turn(monkeypatch, error, ready=ready, unserved_s=UNSERVED_LIMIT_S)

    turn.control.release_turn.assert_not_called()
    assert turn.finish.call_args.args[:2] == ("failed", run_failure.SERVER_AWAY)


def test_each_hand_back_waits_longer_and_none_is_one_too_many_by_count(monkeypatch):
    waits = []
    for before in range(6):
        turn = _turn(
            monkeypatch,
            _REFUSED,
            ready=False,
            attempt_no=before + 9,
            unserved_attempts=before,
            unserved_s=UNSERVED_LIMIT_S - 1,
        )
        waits.append(turn.control.release_turn.call_args.kwargs["retry_after_s"])

    assert waits == [30, 60, 120, 240, 240, 240]


@pytest.mark.parametrize(("unserved", "goes_back"), [(2, True), (0, False)])
def test_an_outage_uses_up_no_other_limit(unserved, goes_back):
    job = replace(_JOB, attempt_no=3, unserved_attempts=unserved)
    unanswered = HandBack(CONTROL_PLANE_UNAVAILABLE, "no answer")

    assert fails_instead(job, unanswered) is not goes_back


@pytest.mark.parametrize("error", [_REFUSED, _FORGOTTEN])
def test_a_message_the_agent_may_have_is_never_sent_again(monkeypatch, error):
    def configure(_control: Any, supervisor: Any, _finish: Any) -> None:
        supervisor.ready.return_value = False
        monkeypatch.setattr(
            shared_live_attempt, "_stream_shared_agent_turn", Mock(side_effect=error)
        )

    _result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    control.release_turn.assert_not_called()
    assert finish.call_args.args[0] == "failed"


@pytest.mark.parametrize("answer", ["lost", "refused"])
def test_an_admission_without_an_answer_is_left_to_the_control_plane(monkeypatch, answer):
    """It knows whether the message was admitted, and takes no admitted one back."""
    sent = Mock()

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        control.admit_chat_turn.side_effect = (
            httpx.ReadError("connection reset") if answer == "lost" else _FORGOTTEN
        )
        control.release_turn.side_effect = LeaseLost("the message was admitted")
        supervisor.ready.return_value = True
        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", sent)

    _result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, heart=lease_heart(ttl=0.0)
    )

    # The prompt goes to the agent after a confirmed admission only.
    sent.assert_not_called()
    assert finish.call_args.args[0] == "failed"
    reasons = [call.args[0] for call in control.release_turn.call_args_list]
    assert set(reasons) == ({CONTROL_PLANE_UNAVAILABLE} if answer == "lost" else set())


@pytest.mark.parametrize(
    "error", [_FORGOTTEN, _REFUSED, SandboxManagerError(503, MANAGER_NOT_READY)]
)
def test_a_message_goes_back_when_its_restore_point_finds_no_sandbox_manager(monkeypatch, error):
    """Admitted, it would fail at its prompt, and a new chat would lose its context for nothing."""
    monkeypatch.setenv("AGENT_RESTORE_POINTS_PER_SANDBOX", "20")

    def configure(_control: Any, supervisor: Any, _finish: Any) -> None:
        supervisor.restore_point.side_effect = error

    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    assert result == 0
    control.admit_chat_turn.assert_not_called()
    control.release_turn.assert_called_once_with("sandbox_manager_unavailable", retry_after_s=30)
    finish.assert_not_called()


def test_a_restore_that_never_reached_the_sandbox_manager_is_no_failed_restore(monkeypatch):
    """The control plane counts failed restores against the checkpoint."""
    turn = _restoring_turn(
        monkeypatch, acquire_error=_REFUSED, group_after_abandon={"state": "cold"}
    )

    assert turn.control.release_turn.call_args.args == ("sandbox_manager_unavailable",)


def test_a_host_claims_nothing_while_its_sandbox_manager_is_away(service, monkeypatch):
    _identity, backend, _released = service
    answers = iter([False, False])
    asked: list[bool] = []

    class SandboxManager(_SettingsSandboxManager):
        def ready(self) -> bool:
            asked.append(next(answers, True))
            return asked[-1]

    queue = _queue([])
    claimed_after: list[int] = []

    def claim(**kwargs: Any) -> dict | None:
        claimed_after.append(len(asked))
        return queue(**kwargs)

    monkeypatch.setattr(host_service, "sandbox_manager_from_env", SandboxManager)
    monkeypatch.setattr(host_service, "claim_payload", claim)

    assert _serve(backend, launch=Mock()) == 0
    assert asked[:2] == [False, False]
    assert claimed_after[0] == 3


@pytest.mark.parametrize("away", [True, False])
def test_a_change_of_the_sandbox_manager_is_reported_once(away):
    pool, manager = Mock(), Mock()
    manager.client.return_value.__enter__ = lambda _self: SimpleNamespace(ready=lambda: not away)
    manager.client.return_value.__exit__ = Mock(return_value=False)
    before = "" if away else host_service.SANDBOX_MANAGER_AWAY
    status = SimpleNamespace(sandbox_manager_error=before)
    loop = SimpleNamespace(sandbox_manager=manager, status=status, pool=pool)

    for _pass in range(2):
        assert host_service._ClaimLoop._sandbox_manager_ready(loop) is not away

    assert bool(status.sandbox_manager_error) is away
    pool.wake.assert_called_once_with()


def _health(status: int = 200, **body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


@pytest.mark.parametrize(
    ("answer", "ready"),
    [
        (_health(ok=True, sandbox_archives={"enabled": False}), True),
        (_health(ok=True, sandbox_archives={"supervisor_ready": True}), True),
        (_health(ok=True, sandbox_archives={"supervisor_ready": False}), False),
        (_health(401, detail="refused"), True),
        (_health(503, detail=MANAGER_STOPPING), False),
        (httpx.ConnectError("connection refused"), False),
        (httpx.ReadTimeout("no answer"), False),
    ],
)
def test_a_sandbox_manager_is_ready_when_it_serves_chats(answer, ready):
    def handle(_request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    client = SandboxManagerClient("http://manager.internal", "token")
    client.close()
    client._client = httpx.Client(transport=httpx.MockTransport(handle))

    assert client.ready() is ready


@pytest.mark.parametrize(("ready", "admitted"), [(False, False), (True, False), (False, True)])
def test_a_turn_that_fails_before_its_sandbox_goes_back_too(monkeypatch, ready, admitted):
    """Its host could not read the sandbox image, as while Docker restarts with the manager."""
    backend = ContainerBackend(image="img")
    monkeypatch.setattr(backend, "version_stamp", Mock(side_effect=SandboxError("no Docker")))
    control = Mock(cancel_requested=False, admission_asked=admitted)
    monkeypatch.setattr(turn_child, "ControlPlane", Mock(return_value=control))
    monkeypatch.setattr(
        turn_child, "Heartbeater", Mock(return_value=lease_heart(start=Mock(), stop=Mock()))
    )
    manager = Mock(**{"ready.return_value": ready})
    monkeypatch.setattr(turn_child, "sandbox_manager_from_env", Mock(return_value=manager))

    code = turn_child.run_turn(
        _JOB, base_url="http://control", worker_id="runner-1", backend=backend, host="host-a"
    )

    if ready or admitted:
        assert code == 2
        control.release_turn.assert_not_called()
        control.finish.assert_called_once_with("failed", "attempt dispatch failed (SandboxError)")
    else:
        assert code == 0
        assert control.release_turn.call_args.args == ("sandbox_manager_unavailable",)
        control.finish.assert_not_called()
    assert manager.close.called is not admitted


@pytest.mark.parametrize("thread_id", ["athr_source", "athr_peer"])
def test_a_restarted_supervisor_says_that_it_does_not_know_an_activation(thread_id):
    """Of a chat it found again by its container, and of one no manifest has named yet."""
    manager = _Manager()
    lease = hooked_supervisor(manager).acquire(
        _spec(),
        thread_id=thread_id,
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=False,
        manifest=_members(),
    )
    restarted = hooked_supervisor(manager)
    restarted.reconcile()

    with pytest.raises(ActivationUnknown):
        restarted.ensure_resident(
            thread_id, lease.token, _launch(thread_id, native_session_id=None, slot=0)
        )


@pytest.mark.parametrize("gone", [True, False])
def test_a_supervisor_that_released_an_activation_does_not_say_that_it_restarted(gone):
    supervisor = hooked_supervisor(_Manager())
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=False,
        manifest=_members(),
    )
    supervisor.abandon("athr_source", lease.token, lost=False)
    if gone:
        supervisor.state.members.pop("athr_source")

    with pytest.raises(SessionLeaseLost) as refused:
        supervisor.sign_in_wait("athr_source", lease.token)
    assert not isinstance(refused.value, ActivationUnknown)
