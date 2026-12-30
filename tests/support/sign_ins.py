"""Sandbox Managers whose sign-in terminals are stand-ins."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from tests.support.control_plane_wire import ControlPlaneWire
from tests.support.sandbox_manager_stand_ins import (
    RunningTerminalProcess,
    SharedSupervisor,
    manager_app,
)

from cloud_agent_host import ephemeral_sign_in
from cloud_agent_host.kept_logins import KeptLoginCopy

if TYPE_CHECKING:
    import pytest

#: The first disposable sign-in.
SIGN_IN = "sgn_" + "a" * 18


class SignInSupervisor(SharedSupervisor):
    """A supervisor whose chat has a ``login`` that its owner made in its Terminal."""

    def __init__(self) -> None:
        super().__init__()
        self.failure: Exception | None = None
        self.login: KeptLoginCopy | None = KeptLoginCopy(
            data=b"the-login", digest="d" * 64, base=None, signed_in_at=1_700_000_000
        )

    def new_sign_in(self, thread_id: str, *, runtime_id: str, slot_id: int) -> KeptLoginCopy | None:
        if self.failure is not None:
            raise self.failure
        self.calls.append(("new_sign_in", thread_id, runtime_id, slot_id))
        return self.login


class SignInRunner:
    """What starts a disposable sandbox for a sign-in, whose CLI runs until it is told to end."""

    def __init__(self) -> None:
        self.failure: Exception | None = None
        self.login: KeptLoginCopy | None = KeptLoginCopy(
            data=b"the-login", digest="d" * 64, base=None
        )
        self.asked: list[dict[str, Any]] = []
        self.shells: list[RunningTerminalProcess] = []

    def start(self, **asked: Any) -> Any:
        if self.failure is not None:
            raise self.failure
        self.asked.append(asked)
        self.shells.append(RunningTerminalProcess())
        return SimpleNamespace(
            process=self.shells[-1], harvest=lambda: self.login, cleanup=lambda: None
        )

    def containers(self) -> dict[str, str]:
        return {}


def login_ends(runner: SignInRunner, sign_ins: Any) -> None:
    """End the CLI of the first of ``sign_ins`` as a finished login does."""
    runner.shells[0].kill()
    sign_ins.get(SIGN_IN)._pump_thread.join(timeout=5)


def first_sign_in_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the first sign-in the id :data:`SIGN_IN`, where the product's are random."""
    ids = iter("abcdefgh")
    monkeypatch.setattr(
        ephemeral_sign_in, "secrets", SimpleNamespace(token_urlsafe=lambda size: next(ids) * size)
    )


class SignInManager:
    """The app, the control plane's client in front of it, and what stands behind it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.supervisor, self.runner = SignInSupervisor(), SignInRunner()
        first_sign_in_is_named(monkeypatch)
        app = manager_app(self.supervisor, ephemeral_sign_in_runner=self.runner)
        self.sign_ins = app.state.context.ephemeral_sign_ins
        self.wire = ControlPlaneWire(app, monkeypatch)

    def login_ends(self) -> None:
        """End the CLI of the first sign-in as a finished login does."""
        login_ends(self.runner, self.sign_ins)
