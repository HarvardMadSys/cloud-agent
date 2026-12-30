"""An install script runs again in a workspace that its turn empties."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from tests.support.archive_policy import hooked_supervisor
from tests.support.process_backend import ProcessBackend
from tests.unit.test_repository_environments import _Backend
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment.environment_preparation import EnvironmentPreparation
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_shared.environment import BoundEnvironment

_CHAT = "athr_source"
_FINGERPRINT = "f" * 64


def _bound(fingerprint: str = _FINGERPRINT) -> BoundEnvironment:
    return BoundEnvironment(
        binding_id="bound",
        setup_script="install",
        start_script="start",
        setup_fingerprint=fingerprint,
    )


class _Marked(_Backend):
    """A container that holds the marker of its installation."""

    def __init__(self) -> None:
        super().__init__()
        self.marker: bytes | None = None
        self.manager.markers.read_environment_setup_marker = lambda _spec, **_: self.marker
        self.manager.markers.write_environment_setup_marker = lambda _spec, payload, **_: (
            self._hold(payload)
        )
        self.manager.markers.clear_environment_setup_marker = lambda _spec, **_: self._hold(None)

    def _hold(self, marker: bytes | None) -> None:
        self.marker = marker

    def ran(self) -> list[str]:
        return [call.argv[-1] for call in self.calls]


@pytest.mark.parametrize("fingerprint", [_FINGERPRINT, ""], ids=["saved", "not-saved"])
def test_a_forgotten_installation_runs_again_and_the_start_script_does_not(tmp_path, fingerprint):
    """What that script started still runs in this container."""
    backend, preparer = _Marked(), EnvironmentPreparation(tmp_path)
    preparer.prepare(backend, _bound(fingerprint))

    preparer.forget_installation(backend, "exact-container")

    assert backend.marker is None
    status = preparer.status(backend, "bound")
    assert status["ready"] is False
    # Its owner is not told that the installation succeeded until it has.
    assert [step["phase"] for step in status["steps"]] == ["start"]
    preparer.prepare(backend, _bound(fingerprint))
    assert backend.ran() == ["install", "start", "install"]
    assert preparer.status(backend, "bound")["ready"] is True


def test_an_installation_that_runs_again_after_a_restart_leaves_the_start_script_to_run(tmp_path):
    """The start script's processes ended with the boot before."""
    backend, preparer = _Marked(), EnvironmentPreparation(tmp_path)
    preparer.prepare(backend, _bound())
    preparer.forget_installation(backend, "exact-container")
    backend.boot = "boot-two"

    preparer.prepare(backend, _bound())

    assert backend.ran() == ["install", "start", "install", "start"]
    assert preparer.status(backend, "bound")["ready"] is True


def test_a_restored_container_forgets_the_marker_it_brought(tmp_path):
    """This server has no receipt of it yet, and forgetting makes none."""
    backend = _Marked()
    EnvironmentPreparation(tmp_path / "before").prepare(backend, _bound())
    preparer = EnvironmentPreparation(tmp_path / "after")

    preparer.forget_installation(backend, "exact-container")

    assert not (tmp_path / "after").exists()
    preparer.prepare(backend, _bound())
    assert backend.ran() == ["install", "start", "install", "start"]


@pytest.fixture
def leased():
    """A supervisor, and the lease of a new chat's turn."""
    supervisor = hooked_supervisor(_Manager())
    lease = supervisor.acquire(
        _spec(),
        thread_id=_CHAT,
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=False,
        manifest=_members(),
    )
    return supervisor, lease


def test_no_preparation_starts_while_an_installation_is_forgotten(tmp_path, leased):
    """Not even one of a turn that takes over meanwhile: its installation would be forgotten."""
    supervisor, lease = leased

    def forget(_backend, container_id):
        assert container_id == "container-shared"
        with pytest.raises(SessionBusy):
            supervisor.prepare_environment(
                _CHAT, _bound(), EnvironmentPreparation(tmp_path), activation_owner=lease.token
            )
        raise SandboxError("docker did not answer")

    with pytest.raises(SandboxError, match="docker did not answer"):
        supervisor.forget_installation(
            _CHAT, SimpleNamespace(forget_installation=forget), activation_owner=lease.token
        )
    # A failure ends it, too.
    assert supervisor.state.members[_CHAT].operation_tokens == {}


def test_a_turn_forgets_an_installation_only_under_its_lease(tmp_path, monkeypatch, leased):
    """From the runner's client through the sandbox manager's route."""
    monkeypatch.setenv("AGENT_HOST_CREDENTIAL_FILE", str(tmp_path / "credential"))
    forgotten: list[str] = []
    monkeypatch.setattr(
        EnvironmentPreparation,
        "forget_installation",
        lambda _self, _backend, container_id: forgotten.append(container_id),
    )
    supervisor, lease = leased
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="secret",
        shared_session_supervisor=supervisor,
    )
    client = SandboxManagerClient("http://testserver", "secret")
    client._client.close()
    client._client = TestClient(app, headers=client._client.headers)

    with pytest.raises(SandboxManagerError) as stale:
        client.forget_installation(_CHAT, token="attempt:superseded")
    assert (stale.value.status_code, forgotten) == (409, [])

    client.forget_installation(_CHAT, token=lease.token)
    assert forgotten == ["container-shared"]
    client.close()
