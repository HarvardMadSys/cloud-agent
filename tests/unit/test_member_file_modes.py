"""What a member's CLI creates: open to the group in the workspace, closed where it is private.

The owner's terminal, the Files and Changes views, MCP servers, the browser and Fork siblings run
as other UIDs of the sandbox's one group, and use the workspace while a turn runs.
"""

from __future__ import annotations

import stat
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.owners import launch_connection

from cloud_agent_host.container import chat_sandbox_members
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import MEMBER_TMPFS_ROOT, MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.member_setup.member_homes import (
    close_member_home_step,
    member_home,
    member_tmpdir,
)
from cloud_agent_host.resident import resident_transport
from cloud_agent_host.resident.resident_transport import MEMBER_CLI_UMASK, ResidentTransportFactory

if TYPE_CHECKING:
    from pathlib import Path

_SPEC = ChatSandboxSpec(
    thread_id="athr_member",
    sandbox_id="asbx_group",
    generation=1,
    runtime_id="pi",
    resident_slot_capacity=4,
)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def _guest_command(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], pidfile: Path, **options: Any
) -> list[str]:
    """What the container runs for a member's command, with its PID file at ``pidfile``."""
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    monkeypatch.setattr(
        chat_sandbox_members,
        "spawn_target",
        lambda *_args, **_kwargs: (SimpleNamespace(container_id="cid"), {}),
    )
    started: list[list[str]] = []

    class Started(Exception):
        pass

    def popen(command, **_kwargs):
        started.append(command)
        raise Started

    monkeypatch.setattr(chat_sandbox_members.subprocess, "Popen", popen)
    inside = f"{MEMBER_TMPFS_ROOT}/0/resident-{'0' * 32}.pid"
    with pytest.raises(Started):
        manager.spawn(
            _SPEC,
            argv,
            user_uid=MEMBER_UID_BASE,
            user_gid=manager.backend.gid,
            process_pidfile=inside,
            **options,
        )
    monkeypatch.undo()
    (command,) = started
    return [
        str(pidfile) if part == inside else part for part in command[command.index("cid") + 1 :]
    ]


@pytest.mark.parametrize(
    ("options", "opened"), [({"umask": MEMBER_CLI_UMASK}, 0o060), ({}, 0)], ids=["cli", "other"]
)
def test_a_clis_files_are_open_to_the_group_and_its_pid_file_is_not(
    monkeypatch, tmp_path, options, opened
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    pidfile = tmp_path / "resident.pid"
    command = _guest_command(
        monkeypatch,
        [
            *("/bin/sh", "-c", 'mkdir src; echo code > src/main.py; stat -c %a "$1" > receipt'),
            *("sh", str(pidfile)),
        ],
        pidfile,
        **options,
    )

    subprocess.run(command, cwd=workspace, check=True, timeout=30)

    assert (workspace / "receipt").read_text() == "600\n"
    assert _mode(workspace / "src/main.py") & 0o077 & ~0o004 == opened
    assert _mode(workspace / "src") & 0o060 == opened


def _close_home(home: Path) -> subprocess.CompletedProcess[bytes]:
    argv = [part.replace(member_home(2), str(home)) for part in close_member_home_step(2).argv]
    return subprocess.run(argv, capture_output=True, timeout=30, check=False)


def test_a_members_home_is_closed_with_its_temporary_directory(tmp_path):
    home = tmp_path / "agent-member-2"
    home.mkdir()
    home.chmod(0o755)

    for _start in range(2):
        assert _close_home(home).returncode == 0
        assert _mode(home) == 0o700
        assert _mode(home / ".tmp") == 0o700
        (home / ".tmp/kept").touch()
    assert (home / ".tmp/kept").exists()


@pytest.mark.parametrize("replaced", ["link", "file"])
def test_a_replaced_temporary_directory_is_made_again(tmp_path, replaced):
    home = tmp_path / "agent-member-2"
    shared = tmp_path / "shared"
    for directory in (home, shared):
        directory.mkdir()
        directory.chmod(0o775)
    if replaced == "link":
        (home / ".tmp").symlink_to(shared)
    else:
        (home / ".tmp").touch()

    assert _close_home(home).returncode == 0

    assert not (home / ".tmp").is_symlink()
    assert _mode(home / ".tmp") == 0o700
    assert _mode(shared) == 0o775


def test_a_home_that_is_a_link_is_refused(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    home = tmp_path / "agent-member-2"
    home.symlink_to(tmp_path / "elsewhere")

    refused = _close_home(home)

    assert refused.returncode == 1
    assert b"member home is not this member's" in refused.stderr


def test_a_cli_starts_with_the_group_open_umask_and_its_own_temporary_directory(monkeypatch):
    """``/tmp`` is every member's."""
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    spawned: list[dict[str, Any]] = []
    manager.spawn = lambda _spec, _argv, **options: spawned.append(options)  # type: ignore[method-assign]
    manager.reap_member_processes = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    manager.await_member_launch = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    monkeypatch.setattr(ResidentTransportFactory, "_prepare_runtime_helpers", lambda *_args: None)
    monkeypatch.setattr(resident_transport.MemberPreparation, "run", lambda _self: None)
    launch = ResidentLaunch(
        thread_id="athr_member",
        runtime_id="pi",
        runtime_version=None,
        native_session_id=None,
        model="model",
        reasoning_effort=None,
        credential="residency-grant",
        slot_id=2,
        **launch_connection("pi"),
    )

    context = ResidentTransportFactory(manager)._launch_context(_SPEC, launch, credential="grant")
    context.spawn_live(["pi"], dict(context.base_env))

    ((options),) = spawned
    assert options["umask"] == 0o002
    assert options["env"]["HOME"] == member_home(2)
    assert options["env"]["TMPDIR"] == member_tmpdir(2)
    assert member_tmpdir(2).startswith(member_home(2) + "/")
