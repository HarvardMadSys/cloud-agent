"""A launch reaps its member slot first: earlier processes, credentials and logins.

A slot is reused: when a chat leaves its sandbox (deleted, say), the next chat
placed in its slot runs under the same UID. So every launch, on any source,
drops what earlier launches left on the slot's tmpfs before any plugin installer
or CLI runs as the member, and keeps only the launching chat's own vendor login.
"""

from __future__ import annotations

import json
import subprocess
from functools import partial
from types import SimpleNamespace

import pytest

from cloud_agent_host.container.chat_sandbox import (
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.chat_sandbox_members import MEMBER_REAPER_TARGET
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.subscription_sign_in import member_login_dir

_SPEC = ChatSandboxSpec(
    thread_id="athr_shared",
    sandbox_id="asbx_shared",
    generation=1,
    runtime_id="claude-code",
    resident_slot_capacity=2,
)


def test_member_replacement_reaps_pidfile_group_and_every_same_uid_leftover(monkeypatch):
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    calls: list[tuple[list[str], dict]] = []

    def fake_exec(_spec, argv, **kwargs):
        calls.append((list(argv), kwargs))
        return SimpleNamespace(returncode=0, stdout=b'{"status":0,"stderr":""}\n' * 2, stderr=b"")

    monkeypatch.setattr(manager, "exec_capture", fake_exec)
    login = member_login_dir(0, "athr_shared")

    manager.reap_member_processes(
        _SPEC,
        slot_id=0,
        user_uid=MEMBER_UID_BASE,
        user_gid=manager.backend.gid,
        login_dir=login,
    )

    # The reaper's root probe, then one exec as the member: the reap, then the removals.
    assert len(calls) == 2
    assert "stat -c %u:%g:%a" in calls[0][0][2]
    assert calls[1][0][:3] == ["python3", "-I", "-c"]
    assert calls[1][1]["user_uid"] == MEMBER_UID_BASE
    reap, stale = json.loads(calls[1][1]["input_bytes"])
    assert reap["argv"] == ["python3", "-I", MEMBER_REAPER_TARGET, "reap", str(MEMBER_UID_BASE)]
    assert reap["input"] == "" and reap["reaps"], "only the runner itself joins the baseline"
    assert "resident-*.pid" in stale["argv"][2]
    # The chat's own login is an argument, never part of the script.
    assert stale["argv"][-1] == login
    assert login not in stale["argv"][2]
    assert stale["input"] is None


@pytest.mark.parametrize(
    "login_dir",
    [
        f"{MEMBER_TMPFS_ROOT}/1/logins/{'0' * 64}",
        f"{MEMBER_TMPFS_ROOT}/0/logins/../../1/logins/{'0' * 64}",
        f"{MEMBER_TMPFS_ROOT}/0/logins/athr_shared",
        "",
    ],
    ids=["another-slot", "traversal", "not-a-key", "none"],
)
def test_the_login_a_reap_keeps_is_its_own_slots(login_dir):
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    with pytest.raises(ValueError, match="kept login"):
        manager.reap_member_processes(
            _SPEC,
            slot_id=0,
            user_uid=MEMBER_UID_BASE,
            user_gid=manager.backend.gid,
            login_dir=login_dir,
        )


def _reap_here(tmp_path, *, thread_id):
    """Run slot 1's real reap here, with its tmpfs under ``tmp_path/members``."""
    root = tmp_path / "members"
    reaper = tmp_path / "reaper.py"
    reaper.write_text("")

    def exec_capture(spec, argv, *, input_bytes=None, **kwargs):
        # The member tmpfs, here a directory. The reap itself is the reaper's
        # own tests' to exercise.
        local = [part.replace(MEMBER_TMPFS_ROOT, str(root)) for part in argv]
        stdin = (input_bytes or b"").replace(MEMBER_TMPFS_ROOT.encode(), str(root).encode())
        stdin = stdin.replace(MEMBER_REAPER_TARGET.encode(), str(reaper).encode())
        return subprocess.run(local, input=stdin, capture_output=True, check=False)

    manager = SimpleNamespace(
        exec_capture=exec_capture,
        ensure_member_process_reaper=lambda spec: None,
        backend=SimpleNamespace(gid=10001, runtime=None),
    )
    partial(ChatSandboxManager.reap_member_processes, manager)(
        _SPEC,
        slot_id=1,
        user_uid=MEMBER_UID_BASE + 1,
        user_gid=10001,
        login_dir=member_login_dir(1, thread_id),
    )


def _here(tmp_path, path: str):
    return tmp_path / "members" / path.removeprefix(f"{MEMBER_TMPFS_ROOT}/")


@pytest.mark.parametrize("signed_in", [False, True], ids=["key", "sign-in"])
def test_a_launch_finds_no_login_of_a_chat_its_slot_held_before(tmp_path, signed_in):
    """On any source: a chat on a key never runs the sign-in step, which removes them too.

    Nor would a sign-in's step run before a launch's plugin installers.
    """
    earlier = _here(tmp_path, member_login_dir(1, "athr_deleted"))
    earlier.mkdir(parents=True)
    (earlier / ".credentials.json").write_text("the deleted chat's login")
    own = _here(tmp_path, member_login_dir(1, "athr_next"))
    if signed_in:
        own.mkdir(parents=True)
        (own / ".credentials.json").write_text("this chat's own login")

    _reap_here(tmp_path, thread_id="athr_next")

    assert not earlier.exists()
    assert own.is_dir() is signed_in


def test_a_logins_directory_left_as_a_link_is_removed_not_followed(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "kept").mkdir(parents=True)
    logins = tmp_path / "members" / "1" / "logins"
    logins.parent.mkdir(parents=True)
    logins.symlink_to(elsewhere)

    _reap_here(tmp_path, thread_id="athr_next")

    assert not logins.is_symlink()
    assert not logins.exists()
    assert (elsewhere / "kept").is_dir()
