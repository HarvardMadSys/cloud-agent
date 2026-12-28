"""A save from the page whose command is killed, or that meets another one."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.container.chat_sandbox_models import SandboxNotRunning
from cloud_agent_host.retained_workspace import (
    _WRITE_PROGRAM,
    RetainedWorkspaceError,
    write_retained_file,
)

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the programs run on Linux")

_KILLED_AT = {
    "in the middle of the new content": """
import os
_pwrite = os.pwrite
def _cut(fd, data, offset):
    _pwrite(fd, data[: len(data) // 2], offset)
    os.kill(os.getpid(), 9)
os.pwrite = _cut
""",
    "before the new file has the name": """
import os
os.rename = lambda *_a, **_k: os.kill(os.getpid(), 9)
""",
    "after the new file has the name": """
import os
_rename = os.rename
def _then_die(*args, **kwargs):
    _rename(*args, **kwargs)
    os.kill(os.getpid(), 9)
os.rename = _then_die
""",
}
_OLD, _NEW = "old\n" * 50, "new\n" * 100


class _Sandbox:
    """A retained backend whose files belong to its own user; ``faults`` hit its next saves."""

    def __init__(self, root) -> None:
        self.root = root
        self.faults: list[str | SandboxNotRunning] = []
        self.saving = self.most_at_once = 0
        self.spec = SimpleNamespace(resident_slot_capacity=4, sandbox_id=str(root))
        self.manager = SimpleNamespace(exec_capture=self._run, backend=SimpleNamespace(gid=10001))

    def _run(self, _spec, argv, *, input_bytes=None, **_options):
        program = argv[argv.index(CHAT_WORKDIR) - 1]
        arguments = argv[argv.index(CHAT_WORKDIR) + 1 :]
        writes = program == _WRITE_PROGRAM
        if self.faults and (not writes or "settle" not in arguments):
            fault = self.faults.pop(0)
            if isinstance(fault, SandboxNotRunning):
                raise fault
            program = fault + program
        self.saving += writes
        self.most_at_once = max(self.most_at_once, self.saving)
        try:
            return subprocess.run(
                [sys.executable, "-I", "-c", program, str(self.root), *arguments],
                input=input_bytes or b"",
                capture_output=True,
                timeout=30,
                check=False,
            )
        finally:
            self.saving -= writes

    def save(self, content: str = _NEW) -> dict:
        return write_retained_file(
            self,  # type: ignore[arg-type]
            "notes.md",
            content,
            max_write_bytes=2**20,
            max_preview_bytes=2**20,
            max_directory_entries=100,
        )


@pytest.fixture
def sandbox(tmp_path, monkeypatch) -> _Sandbox:
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    (tmp_path / "notes.md").write_text(_OLD)
    return _Sandbox(tmp_path)


@pytest.mark.parametrize("fault", _KILLED_AT.values(), ids=list(_KILLED_AT))
def test_a_save_that_is_killed_once_is_saved(sandbox, tmp_path, fault):
    sandbox.faults = [fault]
    assert sandbox.save()["content"] == _NEW
    assert os.listdir(tmp_path) == ["notes.md"]


@pytest.mark.parametrize("point", list(_KILLED_AT)[:2])
def test_a_save_that_stays_killed_leaves_the_old_file_and_says_so(sandbox, tmp_path, point):
    sandbox.faults = [_KILLED_AT[point]] * 3
    with pytest.raises(RetainedWorkspaceError, match="was not changed") as refused:
        sandbox.save()
    assert refused.value.status_code == 503
    assert (tmp_path / "notes.md").read_text() == _OLD
    assert os.listdir(tmp_path) == ["notes.md"]


def test_a_killed_save_of_a_file_with_two_names_says_that_it_may_be_incomplete(sandbox, tmp_path):
    os.link(tmp_path / "notes.md", tmp_path / "same.md")
    cut = _KILLED_AT["in the middle of the new content"]
    sandbox.faults = [cut] * 3
    with pytest.raises(RetainedWorkspaceError, match="may be incomplete"):
        sandbox.save()
    sandbox.faults = [cut]
    sandbox.save()
    assert (tmp_path / "same.md").read_text() == _NEW


@pytest.mark.parametrize(
    "later",
    [
        ["import os; os.kill(os.getpid(), 9)\n"] * 2,
        [
            """
import errno, os
def _full(*_a):
    raise OSError(errno.ENOSPC, "no room")
os.posix_fallocate = _full
"""
        ],
    ],
    ids=["killed before it began", "no room"],
)
def test_a_later_try_that_changes_nothing_does_not_hide_an_incomplete_file(
    sandbox, tmp_path, later
):
    os.link(tmp_path / "notes.md", tmp_path / "same.md")
    sandbox.faults = [_KILLED_AT["in the middle of the new content"], *later]
    with pytest.raises(RetainedWorkspaceError, match="may be incomplete"):
        sandbox.save()
    assert (tmp_path / "notes.md").read_text() not in (_OLD, _NEW)


def test_a_sandbox_that_ends_after_the_save_does_not_make_it_a_failure(sandbox, tmp_path):
    sandbox.faults = ["", SandboxNotRunning("stopped")]
    answer = sandbox.save()
    assert (answer["content"], answer["writable"]) == (_NEW, True)
    assert (tmp_path / "notes.md").read_text() == _NEW


def test_a_sandbox_that_ends_during_the_save_leaves_it_unconfirmed(sandbox):
    sandbox.faults = [SandboxNotRunning("stopped")]
    with pytest.raises(RetainedWorkspaceError, match="to see whether it was saved"):
        sandbox.save()


def test_two_saves_at_once_run_one_after_the_other(sandbox, tmp_path):
    os.link(tmp_path / "notes.md", tmp_path / "same.md")
    sandbox.faults = ["import time; time.sleep(0.3)\n"]
    contents = ["a\n" * 3000, "b\n" * 2000]
    saves = [threading.Thread(target=sandbox.save, args=(content,)) for content in contents]
    for save in saves:
        save.start()
    for save in saves:
        save.join(20)
    assert sandbox.most_at_once == 1
    assert (tmp_path / "notes.md").read_text() in contents


def _write(root, prefix: str = "") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-c", prefix + _WRITE_PROGRAM, str(root), "notes.md", "1000"],
        input=_NEW.encode(),
        capture_output=True,
        check=False,
    )


@pytest.mark.skipif(os.getuid() == 0, reason="root may write everything")
def test_a_read_only_file_of_the_sandboxs_own_user_is_not_replaced(sandbox, tmp_path):
    (tmp_path / "notes.md").chmod(0o444)
    assert _write(tmp_path).returncode == 49
    assert (tmp_path / "notes.md").read_text() == _OLD


@pytest.mark.skipif(os.getuid() == 0, reason="root may write everything")
def test_a_file_in_a_folder_that_takes_no_new_file_is_saved_in_place(sandbox, tmp_path):
    inode = (tmp_path / "notes.md").stat().st_ino
    tmp_path.chmod(0o555)
    try:
        assert _write(tmp_path).returncode == 0
    finally:
        tmp_path.chmod(0o755)
    assert (tmp_path / "notes.md").read_text() == _NEW
    assert (tmp_path / "notes.md").stat().st_ino == inode


def test_a_saved_file_keeps_its_attributes(sandbox, tmp_path):
    path = tmp_path / "notes.md"
    try:
        os.setxattr(path, "user.kept", b"yes")
    except OSError:
        pytest.skip("this file system has no attributes")
    assert _write(tmp_path).returncode == 0
    assert (path.read_text(), os.getxattr(path, "user.kept")) == (_NEW, b"yes")


@pytest.mark.parametrize("by", ["another file", "a link"])
def test_what_takes_the_name_during_a_save_is_not_replaced(sandbox, tmp_path, by):
    take = (
        "os.replace('other', 'notes.md')"
        if by == "another file"
        else ("os.unlink('notes.md'); os.symlink('other', 'notes.md')")
    )
    (tmp_path / "other").write_text("agent\n")
    prefix = f"""
import os
os.chdir({str(tmp_path)!r})
_fsync = os.fsync
def _swap(fd):
    _fsync(fd)
    {take}
os.fsync = _swap
"""
    assert _write(tmp_path, prefix).returncode == 42
    assert (tmp_path / "notes.md").read_text() == "agent\n"
    assert (tmp_path / "notes.md").is_symlink() is (by == "a link")


def test_a_later_save_removes_what_an_ended_sandbox_left(sandbox, tmp_path):
    left, other = tmp_path / ".cloud-agent-save-1", tmp_path / ".cloud-agent-save-2"
    left.write_text("half")
    other.write_text("half")
    an_hour_ago = time.time() - 3600
    os.utime(left, (an_hour_ago, an_hour_ago))
    assert _write(tmp_path).returncode == 0
    assert sorted(os.listdir(tmp_path)) == [other.name, "notes.md"]
    assert stat.S_IMODE((tmp_path / "notes.md").stat().st_mode) & 0o600 == 0o600
