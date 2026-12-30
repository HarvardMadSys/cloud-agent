"""A server that could not make a new chat's sandbox lets the chat go."""

from __future__ import annotations

import asyncio
import threading
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.copying_manager import CopyingManager
from tests.support.sandbox_manager_stand_ins import manager_app
from tests.support.supervisor_stand_ins import StandInTransportFactory
from tests.unit.test_agent_runner import _run_shared_boundary_case
from tests.unit.test_sandbox_manager_thread_pools import AUTH, IDENTITY

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import MANAGER_NOT_READY, SandboxManagerError
from cloud_agent_host.service.attempt_lease import LeaseLost

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

_NOT_MADE = SandboxManagerError(503, "shared sandbox operation failed")


def _turn(
    monkeypatch: pytest.MonkeyPatch,
    *,
    error: Exception | None = _NOT_MADE,
    unused_error: Exception | None = None,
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
        supervisor.require_unmade_sandbox.side_effect = answers("unused", unused_error)
        if error is not None:
            supervisor.acquire_shared.side_effect = error
        else:
            supervisor.ensure_shared_resident.side_effect = _NOT_MADE

    _run_shared_boundary_case(monkeypatch, 0, None, "claude-code", configure=configure)
    return asked


def test_a_new_chat_whose_sandbox_was_never_made_is_free_for_another_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _turn(monkeypatch) == ["release", "unused", "forget"]


def test_a_chat_stays_if_its_release_did_not_get_through(monkeypatch: pytest.MonkeyPatch) -> None:
    assert set(_turn(monkeypatch, release=(LeaseLost("lease lost"),))) == {"release"}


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
        activation_generation=activation,
    )

    assert ("forget" in asked) is free


@pytest.mark.parametrize(
    "error",
    [
        SandboxManagerError(409, "the sandbox was made, or still may be"),
        # A manager of an older build does not know the question.
        SandboxManagerError(404, "Not Found"),
        SandboxManagerError(
            503, "shared Session Supervisor did not answer in time", timed_out=True
        ),
    ],
    ids=["may be made", "older manager", "no answer"],
)
def test_a_chat_stays_unless_its_server_says_that_it_made_no_sandbox(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    assert _turn(monkeypatch, unused_error=error) == ["release", "unused"]


@pytest.mark.parametrize(
    "kept",
    [
        {"last_settled_job_id": "ajob_previous", "native_session_id": "native-existing"},
        {"container_id": "same-container"},
        # The turn had the sandbox.
        {"error": None},
    ],
)
def test_a_sandbox_that_a_turn_has_had_is_not_forgotten(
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


def _new_chat(sandbox_id: str = _SANDBOX) -> dict[str, Any]:
    member = {"thread_id": _CHAT, "context_status": "new", "resident_slot_id": 0}
    return {
        **IDENTITY,
        "sandbox_id": sandbox_id,
        "generation": 1,
        "expected_container_id": None,
        "members": [member],
        "owner": "attempt:1",
        "activation_generation": 1,
        "has_settled_context": False,
    }


@asynccontextmanager
async def _client(supervisor: SharedChatSessionSupervisor) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=manager_app(supervisor))
    async with httpx.AsyncClient(
        transport=transport, base_url=f"http://host/shared-sandboxes/{_CHAT}/", headers=AUTH
    ) as client:
        yield client


async def _unused(client: httpx.AsyncClient) -> int:
    return (await client.post("unused", json={"sandbox_id": _SANDBOX})).status_code


@pytest.mark.asyncio
async def test_a_sandbox_that_could_not_be_made_leaves_nothing_in_the_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The chat may come back later, with another sandbox."""
    manager, supervisor = _host()
    create = manager.create

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise SandboxError("the disk is full")

    async with _client(supervisor) as client:
        monkeypatch.setattr(manager, "create", refuse)
        assert (await client.post("acquire", json=_new_chat())).status_code == 503

        assert await _unused(client) == 200

        monkeypatch.setattr(manager, "create", create)
        assert (await client.post("acquire", json=_new_chat("asbx_next"))).status_code == 200


@pytest.mark.asyncio
async def test_a_sandbox_that_was_made_but_did_not_start_stays_with_its_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, supervisor = _host()

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise SandboxError("the machine did not start")

    monkeypatch.setattr(manager, "start", refuse)
    async with _client(supervisor) as client:
        assert (await client.post("acquire", json=_new_chat())).status_code == 503

        assert await _unused(client) == 409


@pytest.mark.parametrize("step", ["acquire", "create", "start"])
@pytest.mark.asyncio
async def test_a_sandbox_that_may_still_be_made_stays_with_its_server(
    monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """A request whose caller gave up goes on here, also one that had not begun."""
    manager, supervisor = _host()
    owner: Any = supervisor if step == "acquire" else manager
    do = getattr(owner, step)
    reached, go_on = threading.Event(), threading.Event()

    def wait(*args: Any, **kwargs: Any) -> Any:
        reached.set()
        assert go_on.wait(10)
        return do(*args, **kwargs)

    monkeypatch.setattr(owner, step, wait)
    async with _client(supervisor) as client:
        acquire = asyncio.ensure_future(client.post("acquire", json=_new_chat()))
        assert await asyncio.to_thread(reached.wait, 10)
        acquire.cancel()
        with suppress(asyncio.CancelledError):
            await acquire

        assert await _unused(client) == 409

        go_on.set()
        async with asyncio.timeout(10):
            while not supervisor.owns(_CHAT):
                await asyncio.sleep(0.01)
        # A turn has it now.
        assert await _unused(client) == 409
