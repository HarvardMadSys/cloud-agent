"""A sign-in sandbox nobody owns any more is removed, and one in use never is.

The sandbox manager keeps its sign-ins in memory, so one that crashes or is killed leaves their
sandboxes running, each perhaps with a finished login. The next one finds them by their label.
"""

from __future__ import annotations

import subprocess
from typing import Any

import pytest
from fastapi import HTTPException
from tests.unit.test_chat_group_network import _NAMESPACE, _group_bridge, _spec, _world
from tests.unit.test_pre_task_subscription_sign_in import _FakePrepared, _FakeRunner

from cloud_agent_host import ephemeral_sign_in
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_NAMESPACE_LABEL,
    ENVIRONMENT_TEST_LABEL,
    EPHEMERAL_SIGN_IN_LABEL,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.ephemeral_sign_in import EphemeralSignInManager


class _Runner(_FakeRunner):
    """A host whose containers outlive the process that started them."""

    def __init__(self, found: dict[str, str] | None = None) -> None:
        super().__init__(wait_for_input=True)
        self.found = dict(found or {})
        self.listings = 0
        self.stuck: set[str] = set()
        self.start_fails = False

    def start(self, **kwargs: Any) -> _FakePrepared:
        ref = f"container-{len(self.found)}"
        self.found[ref] = kwargs["session_id"]
        if self.start_fails:
            raise SandboxError("the sandbox did not start")
        return super().start(**kwargs)

    def containers(self) -> dict[str, str]:
        self.listings += 1
        return dict(self.found)

    def remove_leftover(self, container_id: str) -> None:
        if container_id in self.stuck:
            raise SandboxError("Docker is stuck")
        del self.found[container_id]


@pytest.fixture
def clock(monkeypatch):
    """The manager's clock, moved by hand."""
    now = [1000.0]
    monkeypatch.setattr(ephemeral_sign_in.time, "monotonic", lambda: now[0])
    return now


def test_a_new_process_removes_what_an_earlier_one_left_and_nothing_of_its_own(clock) -> None:
    runner = _Runner({"old-1": "sgn_old1", "old-2": "sgn_old2"})
    manager = EphemeralSignInManager(runner=runner)
    created = manager.create(runtime_id="codex")

    manager.remove_leftovers()

    assert list(runner.found.values()) == [created["id"]]
    # Nothing more to look for: Docker is not asked every few seconds.
    clock[0] += 3600
    manager.remove_leftovers()
    assert runner.listings == 1


def test_the_background_thread_looks_for_leftovers_at_once(monkeypatch) -> None:
    runner = _Runner({"old": "sgn_old"})
    manager = EphemeralSignInManager(runner=runner)
    passed = manager._stop
    waits: list[float] = []

    def wait(timeout: float) -> bool:
        waits.append(timeout)
        return True

    monkeypatch.setattr(passed, "wait", wait)
    manager._reap_loop()
    assert runner.found == {} and len(waits) == 1


def test_one_that_cannot_be_removed_is_tried_again_and_keeps_no_other(clock) -> None:
    runner = _Runner({"stuck": "sgn_1", "fine": "sgn_2"})
    runner.stuck.add("stuck")
    manager = EphemeralSignInManager(runner=runner)

    manager.remove_leftovers()
    assert runner.found == {"stuck": "sgn_1"}
    runner.stuck.clear()
    manager.remove_leftovers()
    assert runner.listings == 1, "not before the pause"
    clock[0] += ephemeral_sign_in._LEFTOVER_RETRY_S
    manager.remove_leftovers()
    assert runner.found == {}


def test_a_listing_that_fails_is_tried_again(clock, monkeypatch) -> None:
    runner = _Runner({"old": "sgn_1"})
    manager = EphemeralSignInManager(runner=runner)
    with monkeypatch.context() as patch:
        patch.setattr(runner, "containers", lambda: (_ for _ in ()).throw(SandboxError("down")))
        with pytest.raises(SandboxError):
            manager.remove_leftovers()
    clock[0] += ephemeral_sign_in._LEFTOVER_RETRY_S
    manager.remove_leftovers()
    assert runner.found == {}


@pytest.mark.parametrize("failure", ["start", "cleanup"])
def test_a_failed_start_or_removal_is_made_good_at_the_next_pass(clock, monkeypatch, failure):
    runner = _Runner()
    manager = EphemeralSignInManager(runner=runner)
    manager.remove_leftovers()

    if failure == "start":
        runner.start_fails = True
        with pytest.raises(SandboxError):
            manager.create(runtime_id="codex")
    else:
        created = manager.create(runtime_id="codex")

        def broken(self: _FakePrepared) -> None:
            raise SandboxError("not removed")

        monkeypatch.setattr(_FakePrepared, "cleanup", broken)
        manager.delete(created["id"])
    assert len(runner.found) == 1

    manager.remove_leftovers()
    assert runner.found == {}
    assert manager._owned == set()


def test_a_sign_in_lives_longer_than_codex_s_code(clock) -> None:
    manager = EphemeralSignInManager(runner=_Runner())
    created = manager.create(runtime_id="codex")
    clock[0] += 15 * 60 + 30
    assert manager.get(created["id"]).id == created["id"]
    clock[0] += 60
    with pytest.raises(HTTPException, match="not found"):
        manager.get(created["id"])
    assert manager._owned == {created["id"]}, "a viewer waits for no removal"
    manager.reap()
    assert manager._sessions == {}
    assert manager._owned == set()


def _removing(docker: Any, *, error: str | None = None) -> Any:
    """``docker``, which also removes containers by force, or answers ``error``."""

    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if argv[1:4] != ["container", "rm", "--force"]:
            return docker(argv, **kwargs)
        if error is not None:
            return subprocess.CompletedProcess(argv, 1, "", error)
        container = docker.container(argv[4])
        for network in docker.networks.values():
            network["endpoints"].pop(container["Id"], None)
        docker.containers = {
            key: item for key, item in docker.containers.items() if item is not container
        }
        return subprocess.CompletedProcess(argv, 0, "", "")

    return run


def test_docker_lists_only_this_deployments_sign_ins_and_drops_one_with_its_bridge(monkeypatch):
    manager, docker, _guard = _world(monkeypatch)
    ours = {CHAT_NAMESPACE_LABEL: _NAMESPACE}
    chat, test, sign_in, other = (
        _spec(thread=f"athr_{name}", sandbox=f"asbx_{name}")
        for name in ("chat", "test", "sign_in", "other")
    )
    for ref, spec, extra in (
        ("chat", chat, ours),
        ("test", test, {**ours, ENVIRONMENT_TEST_LABEL: "erun_1"}),
        ("sign-in", sign_in, {**ours, EPHEMERAL_SIGN_IN_LABEL: "sgn_1"}),
        ("other", other, {CHAT_NAMESPACE_LABEL: "sibling", EPHEMERAL_SIGN_IN_LABEL: "sgn_2"}),
    ):
        docker.add_container(
            ref,
            name=spec.container_name,
            labels={**spec.docker_labels(), **extra},
            image=spec.sandbox_image_digest or "img",
            running=True,
        )
    bridge, network = _group_bridge(manager, docker, sign_in, age_s=3600)
    docker.connect(network["Id"], "sign-in", [])
    monkeypatch.setattr(manager.exact, "run", _removing(docker))

    assert manager.ephemeral_sign_in_containers() == {"sign-in": "sgn_1"}
    assert [item.container_id for item in manager.list().readable] == ["chat"]
    manager.remove_leftover_sign_in("sign-in")
    assert manager.ephemeral_sign_in_containers() == {}
    manager.network.prune_orphan_networks([chat])
    assert docker.network(bridge) is None


def test_a_leftover_already_gone_counts_as_removed_and_any_other_error_does_not(monkeypatch):
    manager, docker, _guard = _world(monkeypatch)
    gone = _removing(docker, error="Error response from daemon: No such container: c1")
    monkeypatch.setattr(manager.exact, "run", gone)
    manager.remove_leftover_sign_in("c1")
    monkeypatch.setattr(manager.exact, "run", _removing(docker, error="shim is stuck"))
    with pytest.raises(SandboxError, match="shim is stuck"):
        manager.remove_leftover_sign_in("c1")
