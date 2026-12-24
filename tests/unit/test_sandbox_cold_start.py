"""The order of a new sandbox's start, whose steps overlap or share an exec to save time.

Two things are done early or together: the group's bridge is made while Docker
creates the container, and a Kata guest's network files are written and checked
in one exec. Neither may let anything run in a guest that was not proved, so
these tests hold the order: rules before a bridge, no sandbox on a bridge and no
rule exceptions before the start, files before the check, the check without
root, and the kernel's rules read back last.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from typing import Any

import pytest
from tests.unit.test_chat_group_network import FakeDocker, _spec, _world

from cloud_agent_host.container import guest_root_exec
from cloud_agent_host.container.chat_sandbox import (
    CHAT_BOOTSTRAP_NETWORK,
    ChatSandboxManager,
    RetainedChatFailStopped,
)
from cloud_agent_host.container.guest_root_exec import GUEST_SYNC_FAILED
from cloud_agent_host.container.sandbox import KATA_RUNTIME, SandboxError
from cloud_agent_host.network.guest_network_check import _GUEST_NETWORK_CHECK
from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_shared.operation_profiling import StageRecorder

_SETPRIV = "/usr/bin/setpriv"
# A new chat: a later generation would be restored from a checkpoint.
_SPEC = _spec(generation=1)


def _register(manager: ChatSandboxManager, **options: Any) -> None:
    SharedChatSessionSupervisor(manager)._registration.register_manifest(
        _SPEC,
        [
            SharedMemberManifest(
                thread_id=_SPEC.thread_id,
                native_session_id=None,
                context_status="new",
                resident_slot_id=0,
            )
        ],
        **options,
    )


def _new_world(monkeypatch, **options: Any):
    manager, docker, guard = _world(monkeypatch, **options)
    docker.add_network(CHAT_BOOTSTRAP_NETWORK, subnet="172.17.0.0/16")
    return manager, docker, guard, manager.network.network_for(_SPEC)


def _is(argv: list[str], *command: str) -> bool:
    return tuple(argv[1 : 1 + len(command)]) == command


# ── the bridge is made beside the container ───────────────────────────


def test_the_bridge_is_made_while_docker_creates_the_container(monkeypatch):
    manager, docker, guard, name = _new_world(monkeypatch)
    relay_joined = threading.Event()

    def run(argv, **kwargs):
        if _is(argv, "create"):
            # One after the other, this would wait for a relay that joins only later.
            assert relay_joined.wait(timeout=10), "the bridge waited for the container"
        result = docker(argv, **kwargs)
        if _is(argv, "network", "connect") and argv[-1] == "relay-mcp":
            relay_joined.set()
        return result

    monkeypatch.setattr(manager.exact, "run", run)
    recorder = StageRecorder()

    _register(manager, observer=recorder)

    created = manager.inspect(_SPEC.container_name)
    assert created is not None and not created.running
    assert created.networks == (CHAT_BOOTSTRAP_NETWORK,), "no sandbox joins before its start"
    assert docker.names_on(name) == {"relay-mcp"}
    assert "sync_relays" not in guard.events, "no exceptions before the sandbox has joined"
    assert guard.events[0] == "ensure"
    assert [stage["name"] for stage in recorder.stages] == [
        "host_rules",
        "container_create",
        "group_network_wait",
    ]

    # The start still attaches, reconciles and proves the bridge itself.
    monkeypatch.setattr(manager.network, "_verify_guest_network", lambda *_a, **_k: None)
    docker.calls.clear()
    manager.start(_SPEC)

    assert docker.names_on(name) == {"relay-mcp", created.container_id}
    assert guard.events[-2:] == ["sync_relays", "recheck"]
    assert not any(_is(argv, "network", "create") for argv in docker.calls)
    assert [argv[-1] for argv in docker.calls if _is(argv, "network", "connect")] == [
        created.container_id
    ]


def test_a_host_without_its_rules_gets_neither_a_bridge_nor_a_container(monkeypatch):
    manager, docker, guard, name = _new_world(monkeypatch)
    guard.fail = SandboxError("the rules are missing")

    with pytest.raises(SandboxError, match="rules are missing"):
        _register(manager)

    assert docker.network(name) is None
    assert not any(_is(a, "create") or _is(a, "network", "create") for a in docker.calls)


def test_a_bridge_that_could_not_be_prepared_is_the_starts_to_refuse(monkeypatch):
    manager, docker, guard, _name = _new_world(monkeypatch)
    docker.containers["relay-mcp"]["running"] = False

    _register(manager)

    assert manager.inspect(_SPEC.container_name) is not None
    with pytest.raises(SandboxError, match="no running container on relay network"):
        manager.start(_SPEC)
    assert not any(_is(argv, "start") for argv in docker.calls)
    assert "sync_relays" not in guard.events


@pytest.mark.parametrize("rules", ["enforced", "missing"])
def test_a_host_out_of_threads_creates_the_container_and_leaves_the_bridge_to_its_start(
    monkeypatch, rules
):
    manager, docker, guard, name = _new_world(monkeypatch)
    start_thread = threading.Thread.start

    def refuse(thread):
        if thread.name == "group-network-prepare":
            raise RuntimeError("can't start new thread")
        start_thread(thread)

    monkeypatch.setattr(threading.Thread, "start", refuse)
    if rules == "missing":
        guard.fail = SandboxError("the rules are missing")
        with pytest.raises(SandboxError, match="rules are missing"):
            _register(manager)
        assert not any(_is(argv, "create") for argv in docker.calls)
        return

    _register(manager)

    created = manager.inspect(_SPEC.container_name)
    assert created is not None and not created.running
    assert docker.network(name) is None
    checked: list[str] = []
    monkeypatch.setattr(
        manager.network, "_verify_guest_network", lambda *_a, **_k: checked.append("guest")
    )
    manager.start(_SPEC)
    assert docker.names_on(name) == {"relay-mcp", created.container_id}
    assert checked == ["guest"]
    assert guard.events[-2:] == ["sync_relays", "recheck"]


def test_a_failed_creation_leaves_no_bridge_work_behind_it(monkeypatch):
    """The registration's failure lets another one in, so nothing may still be running."""
    manager, docker, _guard, name = _new_world(monkeypatch)
    failed = threading.Event()

    def run(argv, **kwargs):
        if _is(argv, "create"):
            failed.set()
            return subprocess.CompletedProcess(argv, 1, "", "no space left on device")
        if _is(argv, "network", "create"):
            assert failed.wait(timeout=10)
        return docker(argv, **kwargs)

    monkeypatch.setattr(manager.exact, "run", run)

    with pytest.raises(SandboxError, match="no space left"):
        _register(manager)

    assert not [t for t in threading.enumerate() if t.name == "group-network-prepare"]
    assert docker.names_on(name) == {"relay-mcp"}, "the preparation was not waited for"


# ── a Kata guest's files are written and checked in one exec ──────────


class _Kata(FakeDocker):
    def _container_json(self, container: dict[str, Any]) -> dict[str, Any]:
        return {**super()._container_json(container), "HostConfig": {"Runtime": KATA_RUNTIME}}


def _kata_start(monkeypatch, *, returncode: int = 0, stdout: bytes = b"[]", stderr: bytes = b""):
    """A stopped Kata group, and every exec its start makes, each answered with the arguments."""
    manager, _, guard = _world(monkeypatch, runtime=KATA_RUNTIME)
    docker = _Kata(manager.backend.require_sandbox_network())
    monkeypatch.setattr(manager.exact, "run", docker)
    docker.add_sandbox(_SPEC)
    execs: list[list[str]] = []

    def capture(argv, **_kwargs):
        execs.append(list(argv))
        guard.events.append("guest_exec")
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    monkeypatch.setattr(guest_root_exec, "capture_bounded", capture)
    return manager, docker, guard, execs


def _in_guest(argv: list[str]) -> list[str]:
    """What an exec of the sandbox runs inside it."""
    return argv[argv.index("sandbox-container") + 1 :]


def test_a_kata_start_enters_its_guest_once_and_reads_the_rules_last(monkeypatch):
    manager, docker, guard, execs = _kata_start(monkeypatch)

    started = manager.start(_SPEC)

    assert started.running
    assert len(execs) == 1 and not any(_is(argv, "exec") for argv in docker.calls)
    assert guard.events[-2:] == ["guest_exec", "recheck"]
    assert not manager.exact.guest_unproven("sandbox-container")
    argv = _in_guest(execs[0])
    endpoints = docker.network(manager.network.network_for(_SPEC))["endpoints"]
    assert json.loads(argv[5]) == {"agent-mcp": endpoints["relay-mcp"]["ip"]}
    assert argv[6] == "1.1.1.1"
    # The check itself is the unchanged program, and only the sandbox user runs it.
    uid, gid = manager.backend.uid, manager.backend.gid
    assert uid != 0
    assert argv[7:13] == [
        _SETPRIV,
        f"--reuid={uid}",
        f"--regid={gid}",
        "--clear-groups",
        "--no-new-privs",
        "--",
    ]
    assert argv[13:] == [
        *("/usr/bin/python3", "-I", "-c", _GUEST_NETWORK_CHECK),
        *("1.1.1.1", json.dumps([["agent-mcp", 8000]])),
    ]


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (
            {"returncode": GUEST_SYNC_FAILED, "stdout": b"", "stderr": b"not root-owned"},
            "Kata guest network sync failed: not root-owned",
        ),
        # A failed write is refused whatever else was printed.
        ({"returncode": GUEST_SYNC_FAILED}, "Kata guest network sync failed"),
        ({"stdout": b'["no default route"]'}, "check failed inside the sandbox: no default route"),
        ({"returncode": 1}, "check failed inside the sandbox"),
        ({"stdout": b""}, "check failed inside the sandbox"),
    ],
)
def test_a_kata_guest_that_fails_either_half_is_stopped_and_never_proved(
    monkeypatch, answer, message
):
    manager, docker, _guard, _execs = _kata_start(monkeypatch, **answer)

    with pytest.raises(RetainedChatFailStopped, match=message):
        manager.start(_SPEC)

    assert docker.containers["sandbox-container"]["running"] is False
    assert manager.exact.proven.standing_proof(_SPEC) is None
    assert manager.exact.proven.get(_SPEC) is None


@pytest.mark.parametrize("written", [True, False])
def test_the_check_runs_only_after_the_files_are_written(monkeypatch, tmp_path, written):
    """The guest's shell line, run by a real shell with a stand-in for the write."""
    manager, _docker, _guard, execs = _kata_start(monkeypatch)
    manager.start(_SPEC)
    argv = _in_guest(execs[0])
    files, seen = tmp_path / "files", tmp_path / "seen"
    write = f"open({str(files)!r}, 'w').write('written')"
    check = ["/bin/sh", "-c", 'cat "$1" > "$2"; echo "[]"', "sh", str(files), str(seen)]

    done = subprocess.run(
        [*argv[:4], write if written else "raise SystemExit(1)", *argv[5:7], *check],
        capture_output=True,
        check=False,
    )

    if written:
        assert (done.returncode, done.stdout) == (0, b"[]\n"), done.stderr
        assert seen.read_text() == "written"
    else:
        assert (done.returncode, done.stdout) == (GUEST_SYNC_FAILED, b"")
        assert not seen.exists()


def test_the_check_holds_no_root_and_cannot_regain_it(monkeypatch):
    if os.geteuid() != 0 or shutil.which(_SETPRIV) is None:
        pytest.skip("switching to the sandbox user needs root and setpriv")
    manager, _docker, _guard, execs = _kata_start(monkeypatch)
    manager.start(_SPEC)
    argv = _in_guest(execs[0])

    done = subprocess.run(
        [*argv[:4], "", *argv[5:13], "/bin/cat", "/proc/self/status"],
        capture_output=True,
        text=True,
        check=True,
    )

    status = dict(line.split(":\t", 1) for line in done.stdout.splitlines() if ":\t" in line)
    assert set(status["Uid"].split()) == {str(manager.backend.uid)}
    assert set(status["Gid"].split()) == {str(manager.backend.gid)}
    assert status["Groups"].strip() == ""
    assert int(status["CapPrm"], 16) == int(status["CapEff"], 16) == 0
    assert int(status["CapAmb"], 16) == 0
    assert status["NoNewPrivs"].strip() == "1"
