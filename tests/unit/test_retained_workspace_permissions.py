"""Files and folders whose modes keep the owner out, read and saved by the real host programs.

The programs run as the sandbox's own user, and the agents and the environment's scripts as users
of their own. One user runs them all here, so a run as the sandbox's user has the opens that the
group's bits refuse it refused (``_AS_THE_SANDBOX``).
"""

from __future__ import annotations

import os
import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.workspace import retained_workspace
from cloud_agent_host.workspace.retained_workspace import (
    RetainedWorkspaceError,
    read_retained_file,
    write_retained_file,
)
from cloud_agent_shared.contract.manager_workspaces import REPOSITORY_CLOSED

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the programs run on Linux")

_LIMITS = {"max_preview_bytes": 1024, "max_directory_entries": 100}
_UID = os.getuid()

#: What the kernel does for a user that shares only a file's group.
_AS_THE_SANDBOX = r"""
import os, stat
_open, _access = os.open, os.access
os.getuid = lambda: 10001

def _allowed(info, wanted):
    return (info.st_mode >> 3) & wanted == wanted

def _checked_open(name, flags, mode=0o777, *, dir_fd=None):
    if dir_fd is not None:
        try:
            info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            info = os.fstat(dir_fd)
            wanted = 3 if flags & os.O_CREAT else 1
        else:
            wanted = 6 if flags & os.O_RDWR else 4
        if not _allowed(info, wanted):
            raise PermissionError(13, "Permission denied")
    return _open(name, flags, mode, dir_fd=dir_fd)

os.open = _checked_open
os.access = lambda path, wanted: _allowed(os.stat(path), wanted)
"""


class _Sandbox:
    """A retained backend whose workspace is ``root``; ``runs`` names the user of each command."""

    def __init__(self, root) -> None:
        self.root = root
        self.runs: list[int | None] = []
        self.before_the_second_run = lambda: None
        self.spec = SimpleNamespace(resident_slot_capacity=4, sandbox_id="asbx_1")
        self.manager = SimpleNamespace(exec_capture=self._run, backend=SimpleNamespace(gid=10001))

    def _run(self, _spec, argv, *, user_uid=None, user_gid=None, input_bytes=None, **_options):
        self.runs.append(user_uid)
        *_python, program, _workdir = argv[: argv.index(CHAT_WORKDIR) + 1]
        arguments = argv[argv.index(CHAT_WORKDIR) + 1 :]
        if user_uid is None:
            program = _AS_THE_SANDBOX + program
        else:
            assert (user_uid, user_gid) == (_UID, 10001)
            self.before_the_second_run()
        return subprocess.run(
            [sys.executable, "-I", "-c", program, str(self.root), *arguments],
            input=input_bytes or b"",
            capture_output=True,
            timeout=30,
            check=False,
        )

    def read(self, path: str, *closed: str) -> dict[str, Any]:
        return read_retained_file(self, path, closed=closed, **_LIMITS)  # type: ignore[arg-type]

    def save(self, path: str, content: str, *closed: str) -> dict[str, Any]:
        return write_retained_file(
            self,  # type: ignore[arg-type]
            path,
            content,
            closed=closed,
            max_write_bytes=2048,
            **_LIMITS,
        )


@pytest.fixture
def sandbox(tmp_path, monkeypatch) -> _Sandbox:
    # The user of this test is the first of the sandbox's agents.
    monkeypatch.setattr(retained_workspace, "MEMBER_UID_BASE", _UID)
    tmp_path.chmod(0o775)
    return _Sandbox(tmp_path)


def _file(root, name: str, mode: int, content: str = "old\n"):
    path = root / name
    path.write_text(content)
    path.chmod(mode)
    return path


@pytest.mark.parametrize(
    "mode",
    [
        0o644,
        0o755,
    ],
)
def test_a_file_only_its_agent_may_change_is_saved_as_that_agent(sandbox, tmp_path, mode):
    path = _file(tmp_path, "made.sh", mode)
    os.link(path, tmp_path / "same.sh")
    before = path.stat()

    assert sandbox.read("made.sh")["writable"] is True
    sandbox.runs.clear()
    assert sandbox.save("made.sh", "new\n")["content"] == "new\n"

    assert sandbox.runs == [None, _UID, None]
    after = path.stat()
    kept = ("st_ino", "st_uid", "st_gid", "st_mode", "st_nlink")
    assert [getattr(after, name) for name in kept] == [getattr(before, name) for name in kept]
    assert (tmp_path / "same.sh").read_text() == "new\n"


def test_a_file_the_group_may_change_is_replaced_as_its_agent(sandbox, tmp_path):
    """Only its agent can put a file of its own in the place of the old one."""
    path = _file(tmp_path, "notes.md", 0o664)
    assert sandbox.read("notes.md")["writable"] is True
    sandbox.runs.clear()
    sandbox.save("notes.md", "new\n")
    assert sandbox.runs == [None, _UID, None]
    assert (path.stat().st_uid, path.stat().st_mode & 0o7777) == (_UID, 0o664)


def test_a_file_the_group_may_change_that_has_two_names_is_saved_by_one_command(sandbox, tmp_path):
    path = _file(tmp_path, "notes.md", 0o664)
    os.link(path, tmp_path / "same.md")
    sandbox.save("notes.md", "new\n")
    assert sandbox.runs == [None, None]
    assert (tmp_path / "same.md").read_text() == "new\n"


def test_a_read_only_file_is_shown_as_one_and_not_saved(sandbox, tmp_path):
    path = _file(tmp_path, "upload.csv", 0o444)
    shown = sandbox.read("upload.csv")
    assert (shown["content"], shown["writable"]) == ("old\n", False)
    with pytest.raises(RetainedWorkspaceError, match="do not let you change it") as refused:
        sandbox.save("upload.csv", "new\n")
    assert refused.value.status_code == 409
    assert path.read_text() == "old\n"


def test_a_file_of_a_user_outside_the_sandboxs_agents_is_read_only(sandbox, tmp_path, monkeypatch):
    monkeypatch.setattr(retained_workspace, "MEMBER_UID_BASE", _UID + 1)
    path = _file(tmp_path, "server.log", 0o644)
    assert sandbox.read("server.log")["writable"] is False
    with pytest.raises(RetainedWorkspaceError, match="do not let you change it"):
        sandbox.save("server.log", "new\n")
    assert path.read_text() == "old\n"


@pytest.mark.parametrize("act", ["read", "save"])
def test_a_private_file_stays_closed_and_the_refusal_says_so(sandbox, tmp_path, act):
    path = _file(tmp_path, "key.pem", 0o600)
    with pytest.raises(
        RetainedWorkspaceError, match=r"keep it closed to you\. .*chmod g\+rw"
    ) as no:
        sandbox.read("key.pem") if act == "read" else sandbox.save("key.pem", "new\n")
    assert no.value.status_code == 409
    assert "old" not in no.value.message
    assert path.read_text() == "old\n"


def test_a_folder_the_group_may_not_change_says_so(sandbox, tmp_path):
    folder = tmp_path / "made"
    folder.mkdir()
    folder.chmod(0o755)
    _file(folder, "a.txt", 0o644)
    assert sandbox.read("made")["writable"] is False
    with pytest.raises(RetainedWorkspaceError, match=r"make files in it\. .*chmod g\+rwx"):
        sandbox.save("made/new.txt", "new\n")
    assert sorted(entry.name for entry in folder.iterdir()) == ["a.txt"]
    assert sandbox.save("made/a.txt", "new\n")["content"] == "new\n"

    folder.chmod(0o700)
    for act in (sandbox.read, lambda path: sandbox.save(path, "x")):
        with pytest.raises(RetainedWorkspaceError, match="folder keep it closed to you"):
            act("made/a.txt")


@pytest.mark.parametrize("swap", ["another file", "a link", "nothing"])
def test_only_the_file_that_was_looked_at_is_written(sandbox, tmp_path, swap):
    _file(tmp_path, "a.txt", 0o644)
    outside = _file(tmp_path, "outside", 0o600, "private\n")

    def replace() -> None:
        (tmp_path / "a.txt").rename(tmp_path / "moved")
        if swap == "another file":
            os.link(outside, tmp_path / "a.txt")
        elif swap == "a link":
            (tmp_path / "a.txt").symlink_to(outside)

    sandbox.before_the_second_run = replace
    with pytest.raises(RetainedWorkspaceError):
        sandbox.save("a.txt", "new\n")
    assert outside.read_text() == "private\n"
    assert (tmp_path / "moved").read_text() == "old\n"
    assert (tmp_path / "a.txt").exists() is (swap != "nothing")


@pytest.mark.parametrize("said", [b'{"owner": 0, "file": "1:2"}', b""], ids=["root", "nobody"])
def test_an_answer_that_names_no_user_of_the_sandbox_runs_nothing_as_it(sandbox, tmp_path, said):
    """Nor does it pass for a save."""
    _file(tmp_path, "a.txt", 0o644)
    answer = SimpleNamespace(returncode=retained_workspace._BY_OWNER, stdout=said, stderr=b"")
    users: list[int | None] = []

    def run(_spec, _argv, *, user_uid=None, **_options):
        users.append(user_uid)
        return answer

    sandbox.manager.exec_capture = run
    with pytest.raises(RetainedWorkspaceError, match="invalid data"):
        sandbox.save("a.txt", "new\n")
    assert users == [None]


def test_a_file_whose_agent_cannot_reach_its_folder_is_saved_in_place(sandbox, tmp_path):
    """The group may change the file, and only the sandbox's own user may enter the folder."""
    path = _file(tmp_path, "a.txt", 0o664)
    inode, run = path.stat().st_ino, sandbox.manager.exec_capture

    def out_of_reach(spec, argv, *, user_uid=None, **options):
        if user_uid is None:
            return run(spec, argv, **options)
        sandbox.runs.append(user_uid)
        code = retained_workspace._OUT_OF_REACH
        return SimpleNamespace(returncode=code, stdout=b"", stderr=b"")

    sandbox.manager.exec_capture = out_of_reach
    sandbox.save("a.txt", "new\n")
    assert sandbox.runs == [None, _UID, None, None]
    assert (path.read_text(), path.stat().st_ino) == ("new\n", inode)


@pytest.fixture
def web(tmp_path):
    """``web``, the folder of a repository that is closed to the owner, with an agent's file."""
    folder = tmp_path / "web"
    (folder / ".git").mkdir(parents=True)
    (folder / ".git").chmod(0o775)
    folder.chmod(0o775)
    _file(folder, "a.txt", 0o644)
    return folder


def _refused_as_closed(act) -> None:
    with pytest.raises(RetainedWorkspaceError) as refused:
        act()
    assert refused.value.refusal is REPOSITORY_CLOSED


@pytest.mark.parametrize(
    "moved", ["no", "renamed", "renamed and linked", "another checkout", "private"]
)
def test_no_save_runs_as_an_agent_in_a_closed_repository(sandbox, tmp_path, web, moved):
    kept, path = web / "a.txt", "web/a.txt"
    if moved == "renamed and linked":
        web.rename(tmp_path / "mine")
        (tmp_path / "web").symlink_to("mine")
        kept, path = tmp_path / "mine" / "a.txt", "mine/a.txt"
        with pytest.raises(RetainedWorkspaceError, match="crosses an invalid directory"):
            sandbox.save("web/a.txt", "new\n", "web")
    elif moved == "renamed":
        (tmp_path / "mine").mkdir()
        (tmp_path / "mine").chmod(0o775)
        web.rename(tmp_path / "mine" / "web")
        (tmp_path / "web").symlink_to("mine/web")
        kept, path = tmp_path / "mine" / "web" / "a.txt", "mine/web/a.txt"
    elif moved == "another checkout":
        other = tmp_path / "other"
        other.mkdir()
        other.chmod(0o775)
        (other / ".git").write_text(f"gitdir: {web / '.git'}\n")
        kept, path = _file(other, "a.txt", 0o644), "other/a.txt"
    elif moved == "private":
        web.chmod(0o700)

    _refused_as_closed(lambda: sandbox.save(path, "new\n", "web"))
    _refused_as_closed(lambda: sandbox.read(path, "web"))
    assert set(sandbox.runs) == {None}, "nothing ran as the agent"
    web.is_symlink() or web.chmod(0o775)
    assert kept.read_text() == "old\n"


def test_a_closed_repository_moved_into_place_during_a_save_stays_as_it_is(sandbox, tmp_path, web):
    docs = tmp_path / "docs"
    docs.mkdir()
    docs.chmod(0o775)
    _file(docs, "a.txt", 0o644)

    def replace() -> None:
        docs.rename(tmp_path / "old-docs")
        web.rename(docs)
        web.symlink_to("docs")

    sandbox.before_the_second_run = replace
    _refused_as_closed(lambda: sandbox.save("docs/a.txt", "new\n", "web"))
    assert (docs / "a.txt").read_text() == "old\n"
    assert (tmp_path / "old-docs" / "a.txt").read_text() == "old\n"


def test_an_agents_file_beside_a_closed_repository_is_saved(sandbox, tmp_path, web):
    _file(tmp_path, "notes.sh", 0o755)
    assert sandbox.save("notes.sh", "new\n", "web")["content"] == "new\n"
    assert sandbox.runs == [None, _UID, None]
