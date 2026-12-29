"""A server that could not give a new chat its sandbox leaves nothing of it, and lets the chat go."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.copying_manager import CopyingManager
from tests.support.supervisor_stand_ins import StandInTransportFactory
from tests.unit.test_agent_runner import _run_shared_boundary_case
from tests.unit.test_shared_session_supervisor import _spec

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import MANAGER_NOT_READY, SandboxManagerError
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

_NOT_MADE = SandboxManagerError(503, "shared sandbox operation failed")


def _turn(
    monkeypatch: pytest.MonkeyPatch,
    *,
    error: Exception | None = _NOT_MADE,
    discard_error: Exception | None = None,
    **reserved: Any,
) -> tuple[Any, Any]:
    """Run a new chat's first turn; ``error`` is why it gets no sandbox."""

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        reserve = control.reserve_chat_sandbox.side_effect
        new = {"last_settled_job_id": None, "native_session_id": None, **reserved}
        control.reserve_chat_sandbox.side_effect = lambda seed: {**reserve(seed), **new}
        supervisor.discard_unused_sandbox.side_effect = discard_error
        if error is not None:
            supervisor.acquire_shared.side_effect = error
        else:
            supervisor.ensure_shared_resident.side_effect = _NOT_MADE

    _result, control, supervisor, _finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )
    return control, supervisor


def test_a_new_chat_that_got_no_sandbox_is_free_for_another_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    control, supervisor = _turn(monkeypatch)

    seed = control.reserve_chat_sandbox.call_args.args[0]
    call = supervisor.discard_unused_sandbox.call_args
    assert call.kwargs == {"sandbox_id": seed["sandbox_id"], "generation": 1}
    release = control.abandon_chat_sandbox.call_args.kwargs
    assert (release["lost"], release["sandbox_discarded"]) == (False, True)


def _unreached() -> SandboxManagerError:
    error = SandboxManagerError(503, "shared Session Supervisor is unavailable")
    error.__cause__ = httpx.ConnectError("connection refused")
    return error


def _broken_off() -> SandboxManagerError:
    error = SandboxManagerError(503, "shared Session Supervisor is unavailable")
    error.__cause__ = httpx.RemoteProtocolError("server disconnected")
    return error


@pytest.mark.parametrize(
    ("error", "activation", "free"),
    [
        (_unreached(), 1, True),
        (SandboxManagerError(503, MANAGER_NOT_READY), 1, True),
        # An earlier turn may have got further.
        (_unreached(), 2, False),
        # The manager may have begun.
        (_broken_off(), 1, False),
    ],
)
def test_a_chat_leaves_a_server_whose_manager_is_away_only_if_that_never_began(
    monkeypatch: pytest.MonkeyPatch, error: Exception, activation: int, free: bool
) -> None:
    control, _supervisor = _turn(
        monkeypatch, error=error, discard_error=_unreached(), activation_generation=activation
    )

    assert control.abandon_chat_sandbox.call_args.kwargs.get("sandbox_discarded", False) is free


def test_a_chat_stays_while_its_server_may_still_make_the_sandbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    control, _supervisor = _turn(monkeypatch, discard_error=SandboxManagerError(409, "busy"))

    assert "sandbox_discarded" not in control.abandon_chat_sandbox.call_args.kwargs


@pytest.mark.parametrize(
    "kept",
    [
        {"last_settled_job_id": "ajob_previous", "native_session_id": "native-existing"},
        {"container_id": "same-container"},
        # The turn had the sandbox.
        {"error": None},
    ],
)
def test_a_sandbox_that_a_turn_has_had_is_not_discarded(
    monkeypatch: pytest.MonkeyPatch, kept: dict[str, Any]
) -> None:
    control, supervisor = _turn(monkeypatch, **kept)

    supervisor.discard_unused_sandbox.assert_not_called()
    assert "sandbox_discarded" not in control.abandon_chat_sandbox.call_args.kwargs


_CHAT, _SANDBOX = "athr_source", "asbx_shared"


def _host() -> tuple[CopyingManager, SharedChatSessionSupervisor]:
    manager = CopyingManager()
    supervisor = hooked_supervisor(
        manager,  # type: ignore[arg-type]
        transport_factory=StandInTransportFactory(),  # type: ignore[arg-type]
    )
    return manager, supervisor


def _acquire(supervisor: SharedChatSessionSupervisor) -> Any:
    return supervisor.acquire(
        _spec(),
        thread_id=_CHAT,
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=False,
        manifest=[SharedMemberManifest(thread_id=_CHAT, resident_slot_id=0)],
    )


def _discard(supervisor: SharedChatSessionSupervisor, *, generation: int = 1) -> None:
    supervisor.discard_unused(_CHAT, _SANDBOX, unused_generation=generation)


def test_a_sandbox_that_did_not_start_is_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    manager, supervisor = _host()

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise SandboxError("the machine did not start")

    monkeypatch.setattr(manager, "start", refuse)
    with pytest.raises(SandboxError):
        _acquire(supervisor)

    _discard(supervisor)

    assert manager.did[-1] == f"remove {_SANDBOX}"
    assert not manager.items
    assert not supervisor.state.groups
    assert not supervisor.state.members
    _discard(supervisor)  # an answer that got lost is asked for again


@pytest.mark.parametrize("step", ["create", "start"])
def test_a_sandbox_that_is_still_being_made_is_not_discarded(
    monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """A request whose caller gave up goes on in the sandbox manager."""
    manager, supervisor = _host()
    refused: list[str] = []
    do = getattr(manager, step)

    def discard_meanwhile(*args: Any, **kwargs: Any) -> Any:
        def discard() -> None:
            try:
                _discard(supervisor)
            except SessionBusy:
                refused.append(step)

        other = threading.Thread(target=discard)
        other.start()
        other.join(10)
        return do(*args, **kwargs)

    monkeypatch.setattr(manager, step, discard_meanwhile)

    lease = _acquire(supervisor)

    assert set(refused) == {step}
    assert lease.container_id == f"container-{_SANDBOX}"
    # A turn has it now, and its caller may only have missed the answer.
    with pytest.raises(SessionBusy):
        _discard(supervisor)
    supervisor.abandon(_CHAT, token=lease.token, lost=False)
    with pytest.raises(SessionBusy):
        _discard(supervisor, generation=2)
    assert f"remove {_SANDBOX}" not in manager.did
