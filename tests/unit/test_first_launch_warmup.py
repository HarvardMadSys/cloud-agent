"""A just-booted Kata guest gets its first launch's once-per-container work ahead of it."""

from __future__ import annotations

import logging
import subprocess
import threading
from dataclasses import replace

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.unit.test_guest_observer_warmup import _CONTAINER, _proven_manager, _spec
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec as _group_spec

from cloud_agent_host.container.chat_sandbox_exec import install_once
from cloud_agent_host.container.chat_sandbox_members import MEMBER_REAPER_TARGET
from cloud_agent_host.launch import first_launch_warmup as warmup
from cloud_agent_host.member_setup import runtime_install
from cloud_agent_host.member_setup.compat_helper import helper_key, install_compat_helper
from cloud_agent_host.supervisor import member_sessions


@pytest.fixture
def guest(monkeypatch):
    """A proven Kata guest that records each exec, and holds every trusted file already."""
    manager = _proven_manager()
    execs: list[tuple[list[str], int | None]] = []

    def capture(_spec, argv, **kwargs):
        execs.append((list(argv), kwargs.get("user_uid")))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(manager.commands, "exec_capture", capture)
    monkeypatch.setattr(manager.exact, "require", lambda _spec: manager.exact.proven.get(_spec))

    def refuse(*_args):
        raise AssertionError("a large copy would hold the container's lock during the checkout")

    monkeypatch.setattr(runtime_install, "_marker", refuse)
    return manager, execs


def test_the_first_launch_finds_its_files_and_binary_ready(guest, caplog):
    manager, execs = guest
    spec = replace(_spec(), runtime_version="2.1.337")
    manager.exact.proven.record(spec, manager.exact.proven.get(_spec()))

    warmup.warm_first_launch(manager, spec, _CONTAINER).join(10)

    proven = manager.exact.proven.get(spec)
    assert manager.exact.proven.holds_helper(proven, MEMBER_REAPER_TARGET)
    assert manager.exact.proven.holds_helper(proven, helper_key())
    assert execs[-1][0][-1] == "/opt/runtimes/claude-code/2.1.337/bin/claude"
    assert caplog.records == []
    # Root only: the archive's census of workspace writers must neither stop nor count it.
    assert {uid for _argv, uid in execs} == {0}
    before = len(execs)
    install_compat_helper(manager.commands, spec)
    assert len(execs) == before, "the launch repeats none of it"


def test_a_failed_step_is_left_to_the_launch_and_the_rest_goes_on(guest, monkeypatch, caplog):
    manager, execs = guest

    def broken(*_args):
        raise RuntimeError("no room")

    monkeypatch.setattr(warmup, "install_compat_helper", broken)

    with caplog.at_level(logging.INFO, logger="cloud_agent_host.first_launch_warmup"):
        warmup.warm_first_launch(manager, _spec(), _CONTAINER).join(10)

    assert [(r.event, r.step) for r in caplog.records] == [
        ("first_launch_warmup_failed", "member_loopback_service")
    ]
    assert execs[-1][0][-1] == "claude"


def test_only_the_proven_kata_guest_is_prepared(guest):
    manager, execs = guest

    warmup.warm_first_launch(manager, _spec(), "sha256:replaced").join(10)
    runc = _proven_manager(runtime="runc")

    assert warmup.warm_first_launch(runc, _spec(), _CONTAINER) is None
    assert execs == []


def test_a_launch_that_waited_for_an_install_does_not_repeat_it(guest):
    manager, _execs = guest
    installing, release = threading.Event(), threading.Event()
    installs: list[str] = []

    def install(name: str) -> None:
        installs.append(name)
        installing.set()
        assert release.wait(60)

    warm = threading.Thread(
        target=install_once, args=(manager.commands, _spec(), "/helper", lambda: install("warm-up"))
    )
    warm.start()
    assert installing.wait(30)
    launch = threading.Thread(
        target=install_once, args=(manager.commands, _spec(), "/helper", lambda: install("launch"))
    )
    launch.start()
    launch.join(0.1)
    assert launch.is_alive()
    release.set()
    warm.join(30)
    launch.join(30)

    assert installs == ["warm-up"]


@pytest.mark.parametrize("running", [False, True])
def test_only_an_activation_that_boots_the_guest_prepares_its_first_launch(monkeypatch, running):
    prepared: list[tuple[str, str]] = []
    monkeypatch.setattr(
        member_sessions,
        "warm_first_launch",
        lambda _manager, spec, container_id: prepared.append((spec.container_name, container_id)),
    )
    manager, spec = _Manager(), _group_spec()
    manager.items[spec.container_name] = manager._inspection(spec, running=running)

    lease = hooked_supervisor(manager).acquire(
        spec,
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )

    assert prepared == ([] if running else [(spec.container_name, lease.container_id)])
