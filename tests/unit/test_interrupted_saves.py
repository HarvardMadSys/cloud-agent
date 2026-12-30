"""A save from the page whose command is killed or comes too late."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.container.chat_sandbox_models import SandboxNotRunning
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.workspace import retained_workspace
from cloud_agent_host.workspace.retained_workspace import (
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
        self.before_settling = ""
        self.spec = SimpleNamespace(resident_slot_capacity=4, sandbox_id=str(root))
        self.manager = SimpleNamespace(exec_capture=self._run, backend=SimpleNamespace(gid=10001))

    def _run(self, _spec, argv, *, input_bytes=None, timeout_s: float, **_options):
        program = argv[argv.index(CHAT_WORKDIR) - 1]
        arguments = argv[argv.index(CHAT_WORKDIR) + 1 :]
        writes = program == _WRITE_PROGRAM
        if self.faults and (not writes or "settle" not in arguments):
            fault = self.faults.pop(0)
            if isinstance(fault, SandboxNotRunning):
                raise fault
            program = fault + program
        if "settle" in arguments:
            program, self.before_settling = self.before_settling + program, ""
        try:
            ended = subprocess.run(
                [sys.executable, "-I", "-c", program, str(self.root), *arguments],
                input=input_bytes or b"",
                capture_output=True,
                timeout=timeout_s,
                check=False,
            )
            # Kata passes on only the first write of a command whose input has ended.
            assert ended.stdout.count(b"\n") <= 1
            return ended
        except subprocess.TimeoutExpired as exc:
            raise SandboxError(f"chat sandbox exec failed: {exc}") from exc

    def save(self, content: str = _NEW, *, within: float | None = None) -> dict:
        return write_retained_file(
            self,  # type: ignore[arg-type]
            "notes.md",
            content,
            max_write_bytes=2**20,
            max_preview_bytes=2**20,
            max_directory_entries=100,
            **({} if within is None else {"until": time.monotonic() + within}),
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
    """Half of it is written, and nobody can tell that half from what an agent wrote since."""
    os.link(tmp_path / "notes.md", tmp_path / "same.md")
    sandbox.faults = [_KILLED_AT["in the middle of the new content"]]
    with pytest.raises(RetainedWorkspaceError, match="may be incomplete"):
        sandbox.save()
    assert sandbox.save()["content"] == _NEW
    assert (tmp_path / "same.md").read_text() == _NEW


@pytest.mark.parametrize("fault", _KILLED_AT.values(), ids=list(_KILLED_AT))
@pytest.mark.parametrize("when", ["before the save is looked into", "before the next try"])
def test_what_an_agent_wrote_after_a_killed_try_stays(sandbox, tmp_path, fault, when):
    """The next try writes only over the file as the first one found it."""
    write = f"""
import os
with open({str(tmp_path / "notes.md")!r}, "w") as file:
    file.write("agent\\n")
"""
    if when == "before the next try":
        sandbox.faults = [fault, write]
    else:
        sandbox.faults, sandbox.before_settling = [fault], write
    if when == "before the next try" and fault == _KILLED_AT["after the new file has the name"]:
        # There is no next try: the save was complete.
        assert sandbox.save()["content"] == "agent\n"
    else:
        with pytest.raises(RetainedWorkspaceError, match="was not confirmed"):
            sandbox.save()
    assert (tmp_path / "notes.md").read_text() == "agent\n"
    assert os.listdir(tmp_path) == ["notes.md"]


def test_a_new_file_that_an_agent_made_after_a_killed_try_stays(sandbox, tmp_path):
    (tmp_path / "notes.md").unlink()
    sandbox.faults = ["import os; os.link = lambda *_a, **_k: os.kill(os.getpid(), 9)\n"]
    sandbox.before_settling = f"open({str(tmp_path / 'notes.md')!r}, 'w').write('agent')\n"
    with pytest.raises(RetainedWorkspaceError, match="was not confirmed"):
        sandbox.save()
    assert (tmp_path / "notes.md").read_text() == "agent"


def test_a_save_with_no_time_left_is_not_begun(sandbox, tmp_path):
    with pytest.raises(RetainedWorkspaceError, match="was not saved"):
        sandbox.save(within=1)
    assert (tmp_path / "notes.md").read_text() == _OLD


def test_a_command_that_goes_on_too_late_changes_nothing(sandbox, tmp_path):
    slow = "import os, time; _fsync = os.fsync; os.fsync = lambda fd: (_fsync(fd), time.sleep(1))\n"
    late = _write(tmp_path, slow, "", "", ".cloud-agent-save-late", "", "", "0.5")
    assert late.returncode == retained_workspace._TOO_LATE
    assert (tmp_path / "notes.md").read_text() == _OLD
    assert os.listdir(tmp_path) == ["notes.md"]


def test_a_command_that_gives_no_answer_is_ended_by_its_missing_file(sandbox, tmp_path):
    sandbox.faults = ["import os, time; os.fsync = lambda _fd: time.sleep(30)\n"]
    with pytest.raises(RetainedWorkspaceError, match="was not confirmed"):
        sandbox.save(within=9)
    assert (tmp_path / "notes.md").read_text() == _OLD
    assert os.listdir(tmp_path) == ["notes.md"]


def test_a_temporary_name_that_is_taken_does_not_send_the_save_into_the_file(sandbox, tmp_path):
    os.link(tmp_path / "notes.md", tmp_path / ".cloud-agent-save-taken")
    (tmp_path / "notes.md").unlink()
    (tmp_path / "notes.md").write_text(_OLD)
    taken = _write(tmp_path, "", "", "", ".cloud-agent-save-taken", "", "", "9")
    assert taken.returncode == 49
    assert "was not changed" in taken.stdout.decode()
    assert (tmp_path / "notes.md").read_text() == _OLD


def test_a_sandbox_that_ends_after_the_save_does_not_make_it_a_failure(sandbox, tmp_path):
    sandbox.faults = ["", SandboxNotRunning("stopped")]
    answer = sandbox.save()
    assert (answer["content"], answer["writable"]) == (_NEW, True)
    assert (tmp_path / "notes.md").read_text() == _NEW


def test_a_sandbox_that_ends_during_the_save_leaves_it_unconfirmed(sandbox):
    sandbox.faults = [SandboxNotRunning("stopped")]
    with pytest.raises(RetainedWorkspaceError, match="to see whether it was saved"):
        sandbox.save()


def _write(root, prefix: str = "", *more: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-c", prefix + _WRITE_PROGRAM, str(root), "notes.md", "1000", *more],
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
