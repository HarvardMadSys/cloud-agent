"""A server that could not give a new chat its sandbox leaves nothing of it, and lets the chat go."""

from __future__ import annotations

import threading
from contextlib import suppress
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.copying_manager import CopyingManager
from tests.support.supervisor_stand_ins import StandInTransportFactory
from tests.unit.test_agent_runner import _run_shared_boundary_case
from tests.unit.test_shared_session_supervisor import _spec

from cloud_agent_host.archive.sandbox_deletion_backup import SandboxDeletionBackupService
from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import MANAGER_NOT_READY, SandboxManagerError
from cloud_agent_host.service.attempt_lease import LeaseLost
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest
from cloud_agent_host.turn import interrupted_turn

if TYPE_CHECKING:
    from pathlib import Path

    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

_NOT_MADE = SandboxManagerError(503, "shared sandbox operation failed")


def _turn(
    monkeypatch: pytest.MonkeyPatch,
    *,
    error: Exception | None = _NOT_MADE,
    unused_error: Exception | None = None,
    discard_error: Any = None,
    forget: Any = (True,),
    release: Any = ({"state": "provisioning"},),
    **reserved: Any,
) -> list[str]:
    """Run a new chat's first turn; ``error`` is why it gets no sandbox. What was asked after."""
    asked: list[str] = []

    def answers(name: str, *given: Any) -> Any:
        left = list(given)

        def answer(*_args: Any, **kwargs: Any) -> Any:
            asked.append(name)
            if "activation_generation" in kwargs:
                assert kwargs["activation_generation"] == reserved.get("activation_generation", 1)
            result = left.pop(0) if len(left) > 1 else left[0]
            if isinstance(result, Exception):
                raise result
            return result

        return answer

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        reserve = control.reserve_chat_sandbox.side_effect
        new = {
            "last_settled_job_id": None,
            "native_session_id": None,
            "activation_generation": 1,
            **reserved,
        }
        control.reserve_chat_sandbox.side_effect = lambda seed: {**reserve(seed), **new}
        control.abandon_chat_sandbox.side_effect = answers("release", *release)
        control.forget_unused_sandbox.side_effect = answers("forget", *forget)
        supervisor.require_unused_sandbox.side_effect = answers("unused", unused_error)
        removals = discard_error if isinstance(discard_error, tuple) else (discard_error,)
        supervisor.discard_unused_sandbox.side_effect = answers("remove", *removals)
        if error is not None:
            supervisor.acquire_shared.side_effect = error
        else:
            supervisor.ensure_shared_resident.side_effect = _NOT_MADE

    monkeypatch.setattr(interrupted_turn.time, "sleep", lambda _seconds: None)
    _run_shared_boundary_case(monkeypatch, 0, None, "claude-code", configure=configure)
    return asked


def test_a_new_chat_that_got_no_sandbox_is_free_for_another_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The record goes first, so it never names a container that is gone."""
    assert _turn(monkeypatch) == ["release", "unused", "forget", "remove"]


_REQUEST = httpx.Request("POST", "http://control-plane")


@pytest.mark.parametrize(
    "answer",
    [
        False,  # something else on record refers to the sandbox
        # An older control plane does not know the request.
        httpx.HTTPStatusError("", request=_REQUEST, response=httpx.Response(404)),
        LeaseLost("lease lost"),
    ],
)
def test_a_sandbox_that_stays_on_record_is_not_removed(
    monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    assert _turn(monkeypatch, forget=(answer,)) == ["release", "unused", "forget"]


def test_a_sandbox_whose_release_did_not_get_through_is_not_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert set(_turn(monkeypatch, release=(LeaseLost("lease lost"),))) == {"release"}


def test_a_removal_that_fails_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _turn(monkeypatch, discard_error=(_NOT_MADE, None))

    assert asked == ["release", "unused", "forget", "remove", "remove"]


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
    asked = _turn(
        monkeypatch,
        error=error,
        unused_error=_unreached(),
        discard_error=_unreached(),
        activation_generation=activation,
    )

    assert ("forget" in asked) is free


def test_a_chat_stays_while_its_server_may_still_make_the_sandbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    busy = SandboxManagerError(409, "busy")

    assert _turn(monkeypatch, unused_error=busy) == ["release", "unused"]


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
    assert _turn(monkeypatch, **kept) == ["release"]


_CHAT, _SANDBOX = "athr_source", "asbx_shared"


def _host() -> tuple[CopyingManager, SharedChatSessionSupervisor]:
    manager = CopyingManager()
    supervisor = hooked_supervisor(
        manager,  # type: ignore[arg-type]
        transport_factory=StandInTransportFactory(),  # type: ignore[arg-type]
    )
    return manager, supervisor


def _acquire(supervisor: SharedChatSessionSupervisor, activation: int = 1) -> Any:
    return supervisor.acquire(
        _spec(),
        thread_id=_CHAT,
        owner=f"attempt:{activation}",
        activation_generation=activation,
        has_settled_context=False,
        manifest=[SharedMemberManifest(thread_id=_CHAT, resident_slot_id=0)],
    )


def _require_unused(supervisor: SharedChatSessionSupervisor, *, generation: int = 1) -> None:
    supervisor.require_unused(_CHAT, _SANDBOX, generation=generation, activation_generation=1)


def _discard(supervisor: SharedChatSessionSupervisor, tmp_path: Path) -> None:
    SandboxDeletionBackupService(supervisor, state_dir=tmp_path).discard_unused(
        _CHAT, sandbox_id=_SANDBOX, generation=1, activation_generation=1
    )


def test_a_sandbox_that_did_not_start_is_removed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    manager, supervisor = _host()

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise SandboxError("the machine did not start")

    monkeypatch.setattr(manager, "start", refuse)
    with pytest.raises(SandboxError):
        _acquire(supervisor)

    _require_unused(supervisor)
    _discard(supervisor, tmp_path)

    assert manager.did[-1] == f"remove {_SANDBOX}"
    assert not manager.items
    assert not supervisor.state.groups
    assert not supervisor.state.members
    _discard(supervisor, tmp_path)  # an answer that got lost is asked for again


def test_a_request_that_comes_after_the_removal_makes_no_sandbox(tmp_path: Path) -> None:
    """It waited in the sandbox manager until after its caller, and nothing would own the result."""
    manager, supervisor = _host()
    _discard(supervisor, tmp_path)

    with pytest.raises(RetainedChatLost):
        _acquire(supervisor)

    assert not manager.items


def test_a_sandbox_made_during_the_removal_is_removed_too(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    manager, supervisor = _host()
    service = SandboxDeletionBackupService(supervisor, state_dir=tmp_path)
    create, removals = manager.create, []

    def create_meanwhile(*args: Any, **kwargs: Any) -> Any:
        removal = threading.Thread(
            target=service.discard_unused,
            args=(_CHAT,),
            kwargs={"sandbox_id": _SANDBOX, "generation": 1, "activation_generation": 1},
        )
        removal.start()
        removals.append(removal)
        removal.join(0.2)
        assert removal.is_alive()
        return create(*args, **kwargs)

    monkeypatch.setattr(manager, "create", create_meanwhile)
    with suppress(Exception):  # as far as it gets before the removal
        _acquire(supervisor)
    removals[0].join(10)

    assert not manager.items
    assert not supervisor.state.groups


def test_a_late_removal_leaves_the_sandbox_a_later_turn_got(tmp_path: Path) -> None:
    manager, supervisor = _host()
    lease = _acquire(supervisor, activation=2)
    supervisor.abandon(_CHAT, token=lease.token, lost=False)

    with pytest.raises(SessionBusy):
        _require_unused(supervisor)
    with pytest.raises(SessionBusy):
        _discard(supervisor, tmp_path)

    assert f"remove {_SANDBOX}" not in manager.did
    assert _acquire(supervisor, activation=3).container_id == lease.container_id


@pytest.mark.parametrize("step", ["create", "start"])
def test_a_sandbox_that_is_still_being_made_is_not_unused(
    monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """A request whose caller gave up goes on in the sandbox manager."""
    manager, supervisor = _host()
    refused: list[str] = []
    do = getattr(manager, step)

    def ask_meanwhile(*args: Any, **kwargs: Any) -> Any:
        def ask() -> None:
            try:
                _require_unused(supervisor)
            except SessionBusy:
                refused.append(step)

        other = threading.Thread(target=ask)
        other.start()
        other.join(10)
        return do(*args, **kwargs)

    monkeypatch.setattr(manager, step, ask_meanwhile)

    lease = _acquire(supervisor)

    assert set(refused) == {step}
    assert lease.container_id == f"container-{_SANDBOX}"
    # A turn has it now, and its caller may only have missed the answer.
    with pytest.raises(SessionBusy):
        _require_unused(supervisor)
    supervisor.abandon(_CHAT, token=lease.token, lost=False)
    with pytest.raises(SessionBusy):
        _require_unused(supervisor, generation=2)
