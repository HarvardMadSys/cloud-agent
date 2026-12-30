"""The program that saves and restores a sandbox's workspace, on real files."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import hashlib
import json
import mmap
import os
import random
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.disk_waits import real_fsync, real_syncfs

from cloud_agent_host.workspace_history import (
    ended,
    guest_files,
    program,
    restoring,
    store as store_module,
    tree,
)
from cloud_agent_host.workspace_history.guest_files import HistoryError, open_beneath
from cloud_agent_host.workspace_history.store import LARGE, Store
from cloud_agent_shared.contract.manager_files import RestoreComparison, RestoreOutcome

if TYPE_CHECKING:
    from collections.abc import Iterator

BACKEND = Path(__file__).resolve().parents[2] / "apps/backend"
#: The types of the answers that go on to the control plane.
SENT_ON = {"compare": RestoreComparison, "restore": RestoreOutcome}


class Sandbox:
    """A workspace with its history."""

    def __init__(self, base: Path) -> None:
        self.workspace = base / "workspace"
        self.store = base / "store"
        self.workspace.mkdir()

    def run(self, command: str, **request: Any) -> dict[str, Any]:
        base = {"command": command, "workspace": str(self.workspace), "store": str(self.store)}
        answer = program.run({**base, **request})
        if (sent_on := SENT_ON.get(command)) is not None:
            # A field that the type lacks would be left out on the way.
            assert sent_on.model_validate(answer).model_dump(exclude_unset=True) == answer
        return answer

    def capture(self, **request: Any) -> str:
        return self.run("capture", **request)["point"]

    def write(self, path: str, data: str | bytes = "x", mode: int | None = None) -> Path:
        file = self.workspace / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data.encode() if isinstance(data, str) else data)
        if mode is not None:
            file.chmod(mode)
        return file

    def state(self) -> dict[str, tuple[object, ...]]:
        """What a restore promises, read without the program under test."""
        found: dict[str, tuple[object, ...]] = {}
        for folder, folders, files in os.walk(self.workspace):
            folders[:] = [name for name in folders if name not in tree.PACKAGES]
            for name in folders + files:
                path = Path(folder, name)
                seen = path.lstat()
                key = str(path.relative_to(self.workspace))
                if stat.S_ISLNK(seen.st_mode):
                    found[key] = ("link", os.readlink(path))
                elif stat.S_ISREG(seen.st_mode):
                    data = hashlib.sha256(path.read_bytes()).hexdigest()
                    found[key] = ("file", tree.saved_mode(seen.st_mode), data)
                else:
                    found[key] = (stat.S_IFMT(seen.st_mode),)
        return found


@pytest.fixture
def sandbox(tmp_path: Path) -> Sandbox:
    return Sandbox(tmp_path)


def _edit(sandbox: Sandbox, rnd: random.Random) -> None:
    """One random change to the workspace, of every kind a run can make."""
    root = sandbox.workspace
    everything = [path for path in root.rglob("*") if not path.is_symlink()]
    files = [path for path in everything if path.is_file()]
    writable = [path for path in files if os.access(path, os.W_OK)]
    folders = [root, *(path for path in everything if path.is_dir())]
    name = rnd.choice(["a", "b b", "ünï", "new\nline", "-rf", "c" * 200, ".env"])
    target = rnd.choice(folders) / f"{name}{rnd.randrange(20)}"
    match rnd.randrange(9):
        case 0 | 1:
            if not target.is_dir() or target.is_symlink():
                target.unlink(missing_ok=True)
                target.write_bytes(rnd.randbytes(rnd.choice([0, 10, 5000, LARGE - 1, LARGE + 7])))
        case 2:
            if not os.path.lexists(target):
                target.mkdir()
        case 3:
            if not os.path.lexists(target):
                target.symlink_to(rnd.choice(["a", "/etc/passwd", "../../outside", "gone"]))
        case 4 if writable:
            with rnd.choice(writable).open("ab") as out:
                out.write(b"more")
        case 5 if files:
            rnd.choice(files).chmod(rnd.choice([0o644, 0o755, 0o444, 0o600]))
        case 6 if files:
            rnd.choice(files).unlink()
        case 7 if len(folders) > 1:
            shutil.rmtree(rnd.choice(folders[1:]))
        case 8 if files:
            # A file becomes a folder.
            path = rnd.choice(files)
            path.unlink()
            path.mkdir()
            (path / "inside").write_text("x")


@pytest.mark.parametrize(("seed", "threads"), list(zip(range(12), [1, 4] * 6, strict=True)))
def test_any_point_can_be_restored_exactly(sandbox: Sandbox, seed: int, threads: int) -> None:
    rnd = random.Random(seed)
    points = []
    for _ in range(6):
        for _ in range(25):
            _edit(sandbox, rnd)
        points.append((sandbox.capture(threads=threads), sandbox.state()))
    for _ in range(25):
        _edit(sandbox, rnd)
    latest = sandbox.state()
    first = None
    for point, state in rnd.sample(points, len(points)):
        done = sandbox.run("restore", point=point, threads=threads)
        assert sandbox.state() == state
        assert done["unequal"] == []
        first = first or done["before"]
    assert first is not None
    sandbox.run("restore", point=first, threads=threads)
    assert sandbox.state() == latest


def test_commits_ignored_files_and_deletions_come_back(sandbox: Sandbox) -> None:
    root = sandbox.workspace
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@localhost"]

    def commit(message: str) -> None:
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", message], check=True)

    subprocess.run(["git", "init", "-q", str(root)], check=True)
    sandbox.write(".gitignore", ".env\n")
    sandbox.write(".env", "KEY=1")
    sandbox.write("src/a.py", "one")
    commit("first")
    point, before = sandbox.capture(), sandbox.state()

    sandbox.write(".env", "KEY=2")
    shutil.rmtree(root / "src")
    commit("second")
    sandbox.run("restore", point=point)

    assert sandbox.state() == before
    subprocess.run([*git, "fsck", "--strict"], check=True, capture_output=True)
    log = subprocess.run([*git, "log", "--format=%s"], check=True, capture_output=True, text=True)
    assert log.stdout == "first\n"
    commit_after = subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True)
    assert commit_after.stdout == ""


def test_the_preview_names_what_a_restore_does_and_changes_nothing(sandbox: Sandbox) -> None:
    sandbox.write("kept", "1")
    sandbox.write("edited", "1")
    sandbox.write("deleted/file", "1")
    sandbox.write("large", b"1" * LARGE)
    point = sandbox.capture()
    sandbox.write("edited", "2")
    sandbox.write("large", b"2" * LARGE)
    shutil.rmtree(sandbox.workspace / "deleted")
    sandbox.write("made/new", "1")
    state = sandbox.state()

    preview = sandbox.run("compare", point=point)

    assert sandbox.state() == state
    assert preview["returns"] == {"count": 1, "paths": ["deleted/file"]}
    assert preview["changes"] == {"count": 2, "paths": ["edited", "large"]}
    assert preview["goes"] == {"count": 1, "paths": ["made/new"]}
    assert preview["left_alone"] == {"count": 0, "paths": []}
    done = sandbox.run("restore", point=point)
    assert {key: done[key] for key in ("returns", "changes", "goes")} == {
        key: preview[key] for key in ("returns", "changes", "goes")
    }


def test_packages_and_what_cannot_be_saved_are_left_as_they_are(sandbox: Sandbox) -> None:
    root = sandbox.workspace
    sandbox.write("app.js", "1")
    sandbox.write("node_modules/old/index.js", "1")
    point = sandbox.capture()
    shutil.rmtree(root / "node_modules")
    sandbox.write("node_modules/new/index.js", "2")
    sandbox.write("pkg/node_modules/deep.js", "2")
    sandbox.write("pkg/src.js", "2")
    sandbox.write("private", "2").chmod(0)
    os.mkfifo(root / "pipe")

    done = sandbox.run("restore", point=point)

    assert (root / "node_modules/new/index.js").read_text() == "2"
    assert (root / "pkg/node_modules/deep.js").read_text() == "2"
    assert not (root / "pkg/src.js").exists()
    assert (root / "private").exists() and (root / "pipe").is_fifo()
    assert done["unequal"] == []
    assert done["left_alone"]["paths"] == ["pipe", "pkg/node_modules", "private"]


def test_a_restored_file_gets_the_present_time(sandbox: Sandbox) -> None:
    """With its old time, make would not rebuild what the later contents went into."""
    file = sandbox.write("a.c", "1")
    os.utime(file, (1, 1))
    point = sandbox.capture()
    sandbox.write("a.c", "2")
    before = time.time() - 1
    sandbox.run("restore", point=point)
    assert file.read_text() == "1"
    assert file.stat().st_mtime > before


def test_agents_keep_their_rights_on_restored_files(sandbox: Sandbox) -> None:
    """They belong to the sandbox user now, so agents have only the group's rights."""
    old = os.umask(0o022)
    try:
        sandbox.write("folder/run.sh", "1", 0o4755)
        sandbox.write("folder/readonly", "1", 0o444)
        point = sandbox.capture()
        shutil.rmtree(sandbox.workspace / "folder")
        os.umask(program.UMASK)
        sandbox.run("restore", point=point)
    finally:
        os.umask(old)

    def mode(path: str) -> int:
        return stat.S_IMODE((sandbox.workspace / path).stat().st_mode) & 0o6777

    assert mode("folder/run.sh") == 0o775
    assert mode("folder/readonly") == 0o444
    assert mode("folder") & 0o777 == 0o775


def test_an_unchanged_workspace_keeps_its_point_and_reads_nothing(sandbox: Sandbox) -> None:
    sandbox.write("a", "1")
    sandbox.write("large", b"1" * LARGE)
    time.sleep(0.05)
    first = sandbox.run("capture")
    second = sandbox.run("capture")
    assert (first["files"], first["read"]) == (2, 2)
    assert (second["point"], second["read"]) == (first["point"], 0)


def _copied(sandbox: Sandbox, base: Path) -> tuple[Sandbox, int]:
    """The sandbox's files and history elsewhere, as ``docker cp`` copies them, and until when."""
    base.mkdir()
    for name in ("workspace", "store"):
        shutil.copytree(getattr(sandbox, name), base / name, symlinks=True)
        for path in (base / name).rglob("*"):
            seen = path.lstat()
            whole = seen.st_mtime_ns // 1_000_000_000
            os.utime(path, (whole, whole), follow_symlinks=False)
    copy = Sandbox.__new__(Sandbox)
    copy.workspace, copy.store = base / "workspace", base / "store"
    copy.store.chmod(0o700)
    copied_at = time.time_ns()
    # A capture right after the copy would have the next one read its files again.
    time.sleep(0.05)
    return copy, copied_at


def _settled_capture(sandbox: Sandbox) -> str:
    """A capture that no file's own change is too close to."""
    time.sleep(0.05)
    return sandbox.capture()


def test_a_copy_of_the_files_is_known_without_reading_them(
    sandbox: Sandbox, tmp_path: Path
) -> None:
    for number in range(20):
        sandbox.write(f"src/{number}.py", f"file {number}")
    sandbox.write("large", os.urandom(LARGE + 5))
    first, state = _settled_capture(sandbox), sandbox.state()
    sandbox.write("src/3.py", "edited")
    sandbox.write("src/new.py", "new")
    latest = _settled_capture(sandbox)
    copy, copied_at = _copied(sandbox, tmp_path / "copy")

    known = copy.run("capture", copied_at=copied_at)

    assert (known["point"], known["read"]) == (latest, 0)
    assert copy.run("capture")["read"] == 0, "the copy is known by its own times from then on"
    copy.run("restore", point=first)
    assert copy.state() == state
    assert sandbox.state() != state, "the files it was copied from stay as they are"


def test_a_copy_goes_to_an_earlier_point_at_once(sandbox: Sandbox, tmp_path: Path) -> None:
    sandbox.write("kept", "kept")
    sandbox.write("changed", "before")
    first, state = _settled_capture(sandbox), sandbox.state()
    sandbox.write("changed", "after")
    _settled_capture(sandbox)
    copy, copied_at = _copied(sandbox, tmp_path / "copy")

    done = copy.run("restore", point=first, copied_at=copied_at)

    assert copy.state() == state
    assert done["changes"]["paths"] == ["changed"]


def test_what_changed_after_the_copy_is_read(sandbox: Sandbox, tmp_path: Path) -> None:
    for name in ("same size", "same time", "untouched"):
        sandbox.write(name, "one")
    _settled_capture(sandbox)
    copy, copied_at = _copied(sandbox, tmp_path / "copy")
    copy.write("same size", "two")
    path = copy.workspace / "same time"
    seen = path.stat()
    path.write_text("two")
    os.utime(path, ns=(seen.st_atime_ns, seen.st_mtime_ns))

    done = copy.run("capture", copied_at=copied_at)

    assert done["read"] == 2
    copy.write("same time", "three")
    copy.run("restore", point=done["point"])
    assert path.read_text() == "two"


def test_changes_that_leave_no_trace_in_a_files_times_are_seen(sandbox: Sandbox) -> None:
    file = sandbox.write("tick", "0000")
    for number in range(20):
        file.write_text(f"{number:04}")
        before = sandbox.capture()
        file.write_text(f"{number + 5000:04}")
        assert sandbox.capture() != before


def test_mapped_writes_after_a_capture_are_seen(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = sandbox.write("mapped", b"a" * 4096)
    with file.open("r+b") as opened, mmap.mmap(opened.fileno(), 4096) as shared:
        # What the real call does to this file, without the wait for every other one.
        monkeypatch.setattr(guest_files._libc, "syncfs", lambda _: real_fsync(opened.fileno()) or 0)
        shared[0] = 1
        for number in range(5):
            before = sandbox.capture()
            time.sleep(0.03)
            shared[1] = number + 10
            assert sandbox.capture() != before


def test_writing_a_file_out_lets_the_next_mapped_write_move_its_times(sandbox: Sandbox) -> None:
    file = sandbox.write("mapped", b"a" * 4096)
    with file.open("r+b") as opened, mmap.mmap(opened.fileno(), 4096) as shared:
        shared[0] = 1
        before = file.stat().st_mtime_ns
        # What a flush does to this file, without the wait for every other one on the disk.
        real_fsync(opened.fileno())
        time.sleep(0.03)
        shared[1] = 1
        assert file.stat().st_mtime_ns > before


def test_a_flush_that_failed_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guest_files._libc, "syncfs", real_syncfs)
    with pytest.raises(OSError) as failed:
        guest_files.flush(-1)
    assert failed.value.errno == errno.EBADF


def test_a_write_in_the_same_tick_as_the_reading_is_seen(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Such a file has the times of the one that was read, so only distrusting them helps.

    A newer kernel gives a file that was read a finer time, so the test gives both writes one time.
    """
    file = sandbox.write("a", "read")
    real = tree.Workspace.read_small

    def read_between_writes(self: tree.Workspace, path: str) -> Any:
        known, mode, data = real(self, path)
        assert data == b"read"
        file.write_text("late")
        after = file.stat()
        return known._replace(modified=after.st_mtime_ns, changed=after.st_ctime_ns), mode, data

    with monkeypatch.context() as patch:
        patch.setattr(tree.Workspace, "read_small", read_between_writes)
        first = sandbox.capture()
    assert sandbox.capture() != first


def test_mapped_writes_reach_the_file_before_its_times_are_read(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Until then they leave its times alone. Any other program's flush would hide that here."""
    steps = []
    scan = tree.Workspace.scan
    monkeypatch.setattr(tree, "flush", lambda _opened: steps.append("flush"))
    monkeypatch.setattr(tree.Workspace, "scan", lambda self: steps.append("scan") or scan(self))
    sandbox.capture()
    assert steps == ["flush", "scan"]


#: Runs a command in a process that ends just before its n-th change to files, or commit.
_KILLED = """
import json, os, sys
step, done = int(sys.argv[1]), 0
sys.path[:0] = sys.argv[2:4]
from cloud_agent_host.workspace_history import program
from cloud_agent_host.workspace_history.store import Store
from tests.support.disk_waits import skip_disk_waits

def counted(real):
    def call(*args, **kwargs):
        global done
        done += 1
        if done == step:
            os._exit(9)
        return real(*args, **kwargs)
    return call

for name in ("rename", "unlink", "rmdir", "mkdir", "symlink", "chmod", "link"):
    setattr(os, name, counted(getattr(os, name)))
Store.commit = counted(Store.commit)
skip_disk_waits()  # The machine goes on when the program is killed.
program.run(json.loads(sys.argv[4]))
"""


def _killed_at(step: int, sandbox: Sandbox, command: str, **request: Any) -> bool:
    """Whether the command was killed at ``step``; it needs fewer steps otherwise."""
    request |= {"command": command}
    request |= {"workspace": str(sandbox.workspace), "store": str(sandbox.store)}
    done = subprocess.run(
        [
            *(sys.executable, "-c", _KILLED, str(step)),
            *(str(BACKEND), str(BACKEND.parents[1]), json.dumps(request)),
        ]
    )
    assert done.returncode in (0, 9)
    return done.returncode == 9


def test_a_restore_killed_at_any_step_is_finished_by_the_next_command(tmp_path: Path) -> None:
    step, finished = 0, 0
    while True:
        step += 1
        base = tmp_path / str(step)
        base.mkdir()
        sandbox = Sandbox(base)
        sandbox.write("edited", "1")
        sandbox.write("gone/deep/file", "1")
        sandbox.write("becomes-folder", "1")
        (sandbox.workspace / "link").symlink_to("edited")
        point, target = sandbox.capture(), sandbox.state()
        sandbox.write("edited", "2", 0o755)
        shutil.rmtree(sandbox.workspace / "gone")
        (sandbox.workspace / "becomes-folder").unlink()
        sandbox.write("becomes-folder/x", "2")
        sandbox.write("made/large", b"2" * LARGE)
        (sandbox.workspace / "link").unlink()
        later = sandbox.state()

        if not _killed_at(step, sandbox, "restore", point=point):
            assert sandbox.state() == target
            break
        now = sandbox.run("capture")
        if now["finished_restore"]:
            finished += 1
            assert sandbox.state() == target, step
            sandbox.run("restore", point=now["finished_restore"]["before"])
            assert sandbox.state() == later, step
        else:
            assert sandbox.state() in (later, target), step
    assert step > 20
    assert finished > 5


def test_a_point_survives_a_capture_killed_at_any_step(tmp_path: Path) -> None:
    for step in range(1, 60):
        base = tmp_path / str(step)
        base.mkdir()
        sandbox = Sandbox(base)
        sandbox.write("a", "1")
        point, before = sandbox.capture(), sandbox.state()
        sandbox.write("a", "2")
        sandbox.write("large", b"2" * LARGE)
        # Room for little, so that this capture also trims.
        if not _killed_at(step, sandbox, "capture", most_bytes=LARGE + 1):
            assert step > 5
            return
        if point in _points(sandbox):
            sandbox.run("restore", point=point)
            assert sandbox.state() == before
        later = sandbox.capture()
        state = sandbox.state()
        sandbox.write("a", "3")
        sandbox.run("restore", point=later)
        assert sandbox.state() == state
    pytest.fail("the capture never finished")


def _points(sandbox: Sandbox) -> list[str]:
    opened = Store(str(sandbox.store))
    try:
        return [point.id for point in opened.points()]
    finally:
        opened.close()


def _full(*_args: object, **_kwargs: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def test_a_run_that_filled_the_disk_can_be_undone_and_put_back(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    point, before = sandbox.capture(), sandbox.state()
    sandbox.write("filler", b"2" * (LARGE * 4))
    sandbox.write("a", "2")
    filled = sandbox.state()

    # Copying a large file fails as it does on a full disk.
    monkeypatch.setattr(Store, "_copy", _full)
    done = sandbox.run("restore", point=point)
    assert sandbox.state() == before
    back = sandbox.run("restore", point=done["before"])
    assert sandbox.state() == filled
    # It had to give its only copy back, so there is no point of this state.
    assert back["now"] is None
    monkeypatch.undo()
    assert guest_files._libc.syncfs is not real_syncfs  # Or this waits for the machine's disk.
    again = sandbox.capture()
    (sandbox.workspace / "filler").unlink()
    sandbox.run("restore", point=again)
    assert sandbox.state() == filled


class _SmallDisk:
    """The disk a store sees: every file but the database takes room, as large as it is."""

    def __init__(self, sandbox: Sandbox, patch: pytest.MonkeyPatch, free: int) -> None:
        self._folders = (sandbox.workspace, sandbox.store)
        # A disk this small never had room to set aside.
        (sandbox.store / "reserve").unlink(missing_ok=True)
        self._size = free + self._used()
        copy = Store._copy

        def copied(store: Store, source: int, target: str, size: int) -> None:
            if size > self.free:
                _full()
            copy(store, source, target, size)

        def statvfs(_path: str) -> SimpleNamespace:
            return SimpleNamespace(f_bavail=self.free, f_frsize=1)

        patch.setattr(Store, "_copy", copied)
        patch.setattr(store_module.os, "statvfs", statvfs)

    def _used(self) -> int:
        files = (path for folder in self._folders for path in folder.rglob("*") if path.is_file())
        found = (path.stat() for path in files if not path.name.startswith("db"))
        return sum({entry.st_ino: entry.st_size for entry in found}.values())

    @property
    def free(self) -> int:
        return self._size - self._used()


@pytest.mark.parametrize("free", range(0, 4 << 20, 1 << 18))
def test_a_restore_on_a_nearly_full_disk_leaves_room_to_say_that_it_ended(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, free: int
) -> None:
    for name in ("a", "b", "c"):
        sandbox.write(name, name.encode() * LARGE)
    sandbox.write("small", "1")
    point, before = sandbox.capture(), sandbox.state()
    for name in ("a", "b", "c"):
        sandbox.write(name, name.upper().encode() * LARGE)
    sandbox.write("small", "2")
    after = sandbox.state()
    disk = _SmallDisk(sandbox, monkeypatch, free)
    try:
        done = sandbox.run("restore", point=point)
    except OSError:
        # Only the small file cannot be lent.
        assert free <= store_module._ROOM_TO_END + 3 * store_module._BLOCK
        assert (sandbox.state(), disk.free) == (after, free)
        return
    assert done["unequal"] == []
    assert sandbox.state() == before
    assert disk.free >= store_module._ROOM_TO_END


def _stop_after_replacing(patch: pytest.MonkeyPatch, *paths: str) -> None:
    """Make the next restore end as a killed one does, with only ``paths`` replaced."""
    apply = restoring._apply

    def stop(workspace: Any, changes: list[Any], staged: list[Any]) -> None:
        patch.setattr(restoring, "_apply", apply)
        kept = [[item for item in items if item.path in paths] for items in (changes, staged)]
        apply(workspace, *kept)
        raise KeyboardInterrupt

    patch.setattr(restoring, "_apply", stop)


def test_a_restore_that_replaced_nothing_says_so_after_finishing_an_earlier_one(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    first, target = sandbox.capture(), sandbox.state()
    sandbox.write("a", "2")
    second = sandbox.capture()
    _stop_after_replacing(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        sandbox.run("restore", point=first)
    stage, staged = restoring._stage, []

    def full_the_second_time(*args: Any) -> Any:
        staged.append(args)
        return stage(*args) if len(staged) == 1 else _full()

    monkeypatch.setattr(restoring, "_stage", full_the_second_time)
    with pytest.raises(OSError, match="No space"):
        sandbox.run("restore", point=second)
    assert sandbox.state() == target


def test_an_interrupted_restore_is_finished_with_the_last_room(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new restore would be refused, but giving this one up would leave a mix."""
    for name in ("a", "b"):
        sandbox.write(name, "1")
    point, target = sandbox.capture(), sandbox.state()
    for name in ("a", "b"):
        sandbox.write(name, "2")
    _stop_after_replacing(monkeypatch, "a")
    with pytest.raises(KeyboardInterrupt):
        sandbox.run("restore", point=point)
    assert sandbox.state() != target
    _SmallDisk(sandbox, monkeypatch, 512 * 1024)
    assert sandbox.run("capture")["finished_restore"]
    assert sandbox.state() == target


def test_a_restore_counts_the_folders_it_makes(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(400):
        (sandbox.workspace / f"folder{number}").mkdir()
    point = sandbox.capture()
    for number in range(400):
        (sandbox.workspace / f"folder{number}").rmdir()
    _SmallDisk(sandbox, monkeypatch, store_module._ROOM_TO_END + (1 << 20))
    with pytest.raises(OSError, match="No space"):
        sandbox.run("restore", point=point)
    assert not list(sandbox.workspace.glob("folder*"))


def test_a_restore_that_was_saved_by_a_failed_commit_says_that_it_is_not_over(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    point, before = sandbox.capture(), sandbox.state()
    sandbox.write("a", "2")
    commit = Store.commit

    def commit_and_fail(store: Store) -> None:
        commit(store)
        if store.state(restoring._PENDING) is not None and not store.replacing:
            monkeypatch.setattr(Store, "commit", commit)
            _full()

    monkeypatch.setattr(Store, "commit", commit_and_fail)
    with pytest.raises(HistoryError) as stopped:
        sandbox.run("restore", point=point)
    assert (stopped.value.code, bool(stopped.value.before)) == ("unfinished_restore", True)
    sandbox.run("capture")
    assert sandbox.state() == before


def test_a_restore_that_cannot_undo_its_own_records_says_that_it_replaced_files(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk so full that a rollback fails too."""
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    monkeypatch.setattr(Store, "unshare", _full)
    monkeypatch.setattr(Store, "rollback", _full)
    with pytest.raises(HistoryError) as stopped:
        sandbox.run("restore", point=point)
    assert (stopped.value.code, bool(stopped.value.before)) == ("unfinished_restore", True)


@pytest.mark.parametrize("where", ["write_out", "clear_staging"])
def test_a_restore_that_cannot_be_staged_changes_nothing(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    large = sandbox.write("large", b"2" * LARGE)
    state = sandbox.state()
    with monkeypatch.context() as patch:
        if where == "write_out":
            patch.setattr(Store, "write_out", _full)
        else:
            patch.setattr(restoring, "_stage", _full)
        with pytest.raises(OSError, match="No space"):
            sandbox.run("restore", point=point)
    assert sandbox.state() == state
    # The history must not share the file with the workspace, where it can still be written to.
    assert large.stat().st_nlink == 1
    with large.open("r+b") as out:
        out.write(b"3")
    later = sandbox.capture()
    state = sandbox.state()
    large.unlink()
    sandbox.run("restore", point=later)
    assert sandbox.state() == state


def test_a_lent_file_is_the_stores_own_again_after_a_kill(sandbox: Sandbox) -> None:
    """Killed before it took the file back, or the store would change with the workspace."""
    large = sandbox.write("large", b"1" * LARGE)
    point = sandbox.capture()
    large.unlink()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Store, "_copy", _full)
        patch.setattr(Store, "unshare", _killed)
        with pytest.raises(KeyboardInterrupt):
            sandbox.run("restore", point=point)
    assert large.stat().st_nlink == 2

    done = sandbox.run("capture")["finished_restore"]

    assert done["now"] is not None
    assert large.stat().st_nlink == 1
    with large.open("r+b") as out:
        out.write(b"2")
    sandbox.run("restore", point=point)
    assert large.read_bytes() == b"1" * LARGE


def _killed(*_args: object) -> None:
    raise KeyboardInterrupt


def test_an_interrupted_restore_is_finished_whatever_time_the_command_has(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    point, before = sandbox.capture(), sandbox.state()
    sandbox.write("a", "2")
    with monkeypatch.context() as patch:
        patch.setattr(restoring, "_apply", _killed)
        with pytest.raises(KeyboardInterrupt):
            sandbox.run("restore", point=point)
    with pytest.raises(HistoryError) as stopped:
        sandbox.run("capture", limits={"seconds": -1})
    assert stopped.value.code == "timed_out"
    assert sandbox.state() == before


def test_an_interrupted_restore_that_cannot_be_finished_blocks_nothing(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("large", b"1" * LARGE)
    point = sandbox.capture()
    (sandbox.workspace / "large").unlink()
    later = sandbox.state()
    with monkeypatch.context() as patch:
        patch.setattr(restoring, "_apply", _killed)
        with pytest.raises(KeyboardInterrupt):
            sandbox.run("restore", point=point)
    next((sandbox.store / "large").iterdir()).write_bytes(b"2" * LARGE)

    with pytest.raises(HistoryError) as failed:
        sandbox.capture()

    # The command was not asked for that restore.
    assert failed.value.code == "earlier_restore"
    assert failed.value.before is not None
    sandbox.capture()
    sandbox.write("more", "1")
    sandbox.run("restore", point=failed.value.before)
    assert sandbox.state() == later


def test_a_restore_that_is_asked_for_again_names_its_own_failure(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("large", b"1" * LARGE)
    point = sandbox.capture()
    (sandbox.workspace / "large").unlink()
    with monkeypatch.context() as patch:
        patch.setattr(restoring, "_apply", _killed)
        with pytest.raises(KeyboardInterrupt):
            sandbox.run("restore", point=point, id="request-1")
    next((sandbox.store / "large").iterdir()).write_bytes(b"2" * LARGE)
    with pytest.raises(HistoryError) as failed:
        sandbox.run("restore", point=point, id="request-1")
    assert (failed.value.code, bool(failed.value.before)) == ("unfinished_restore", True)


@pytest.mark.parametrize("key", [restoring._PENDING, ended._STATE])
def test_a_restore_whose_end_cannot_be_kept_names_the_point_before_it(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    """The files are restored by then, so it is no restore that did nothing."""
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    later = sandbox.state()
    real = Store.set_state

    def set_state(self: Store, state: str, value: bytes | None) -> None:
        real(self, state, value)
        if state == key and (value is None or key == ended._STATE):
            _full()

    with monkeypatch.context() as patch:
        patch.setattr(Store, "set_state", set_state)
        with pytest.raises(HistoryError) as stopped:
            sandbox.run("restore", point=point, id="r1")
    assert (stopped.value.code, bool(stopped.value.before)) == ("unfinished_restore", True)
    sandbox.run("restore", point=stopped.value.before)
    assert sandbox.state() == later


def test_a_commit_that_failed_and_rolled_back_keeps_its_own_reason(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    later = sandbox.state()
    real = Store.commit
    failed = []

    def commit(self: Store) -> None:
        if self.state(restoring._PENDING) is not None and not failed:
            failed.append(True)
            self._database.execute("rollback")
            raise HistoryError("no_space", "the disk has no room for the history")
        real(self)

    monkeypatch.setattr(Store, "commit", commit)
    with pytest.raises(HistoryError) as refused:
        sandbox.run("restore", point=point)
    assert (refused.value.code, refused.value.before) == ("no_space", None)
    assert sandbox.state() == later


def test_a_restore_is_done_though_no_room_can_be_set_aside_after_it(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    point, before = sandbox.capture(), sandbox.state()
    sandbox.write("a", "2")
    monkeypatch.setattr(Store, "fill_reserve", _full)
    assert sandbox.run("restore", point=point)["before"]
    assert sandbox.state() == before


def test_a_repeated_request_is_answered_and_not_done_again(sandbox: Sandbox) -> None:
    """Its first answer was lost. Done again, its point would hold the restored files."""
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    first = sandbox.run("restore", point=point, id="once")
    sandbox.write("a", "3")
    again = sandbox.run("restore", point=point, id="once")
    assert (sandbox.workspace / "a").read_text() == "3"
    assert again == {**first, "repeated": True}
    sandbox.run("restore", point=first["before"], id="back")
    assert (sandbox.workspace / "a").read_text() == "2"


def test_a_repeated_request_is_answered_after_a_kill(sandbox: Sandbox) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(restoring, "_apply", _killed)
        with pytest.raises(KeyboardInterrupt):
            sandbox.run("restore", point=point, id="once")
    again = sandbox.run("restore", point=point, id="once")
    assert (sandbox.workspace / "a").read_text() == "1"
    assert again["changes"]["paths"] == ["a"]
    sandbox.run("restore", point=again["before"], id="back")
    assert (sandbox.workspace / "a").read_text() == "2"


def _cut_short(sandbox: Sandbox, point: str, request_id: str, **asked: int) -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(restoring, "_apply", _killed)
        with pytest.raises(KeyboardInterrupt):
            sandbox.run("restore", point=point, id=request_id, **asked)


def _ended(answer: dict[str, Any]) -> list[str]:
    return [restore["id"] for restore in answer["ended_restores"]]


@pytest.mark.parametrize("killed", [True, False])
def test_restores_nobody_heard_of_are_told_to_every_later_one(
    sandbox: Sandbox, killed: bool
) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    if killed:
        _cut_short(sandbox, point, "r1")
    else:
        sandbox.run("restore", point=point, id="r1")

    second = sandbox.run("restore", point=point, id="r2")
    assert _ended(second) == ["r1"]
    captured = sandbox.run("capture")
    assert _ended(captured) == _ended(sandbox.run("capture")) == ["r1", "r2"]
    first = captured["ended_restores"][0]
    assert first["changes"] == {"count": 1, "paths": ["a"]}
    # Either request may still be repeated.
    for request in ("r1", "r2"):
        assert sandbox.run("restore", point=point, id=request)["repeated"] is True
    sandbox.run("restore", point=first["before"])
    assert (sandbox.workspace / "a").read_text() == "2"


@pytest.mark.parametrize("came_first", ["run", "restore"])
def test_a_restore_held_up_on_its_way_is_not_done_after_what_came_first(
    sandbox: Sandbox, came_first: str
) -> None:
    sandbox.write("a", "1")
    point = sandbox.run("capture", asked_until=10)["point"]
    sandbox.write("a", "2")
    done = sandbox.run("restore", point=point, id="done", asked_at=20)
    assert done["heard"] == {"since": 10, "until": 19}
    if came_first == "run":
        heard = sandbox.run("capture", asked_until=40)["heard"]
        assert heard == {"since": 10, "until": 40}
    else:
        assert sandbox.run("restore", point=point, id="later", asked_at=40)["heard"]["until"] == 39
    sandbox.write("a", "work since")
    with pytest.raises(HistoryError) as refused:
        sandbox.run("restore", point=point, id="late", asked_at=30)
    assert (refused.value.code, refused.value.before) == ("outdated", None)
    assert (sandbox.workspace / "a").read_text() == "work since"
    # What was done is known still, and a new request is no late one.
    assert sandbox.run("restore", point=point, id="done", asked_at=20)["repeated"] is True
    assert sandbox.run("restore", point=point, id="new", asked_at=50)["repeated"] is False


def test_a_store_says_from_when_it_knows_every_restore(sandbox: Sandbox) -> None:
    """A new one, or one that forgot some, cannot tell of those before."""
    assert sandbox.run("capture")["heard"] == {"since": 0, "until": 0}
    point = sandbox.run("capture", asked_until=100)["point"]
    assert sandbox.run("capture", asked_until=90)["heard"] == {"since": 100, "until": 100}
    for number in range(1, 9):
        done = sandbox.run("restore", point=point, id=f"r{number}", asked_at=100 + 10 * number)
    assert done["heard"] == {"since": 100, "until": 179}
    # It forgets the first, though its end may be known: nothing says that it is.
    done = sandbox.run("restore", point=point, id="r9", asked_at=190)
    assert done["heard"] == {"since": 110, "until": 189}
    assert _ended(done) == [f"r{number}" for number in range(2, 9)]
    shutil.rmtree(sandbox.store)
    assert sandbox.run("capture", asked_until=200)["heard"] == {"since": 200, "until": 200}


def test_a_history_from_a_checkpoint_cannot_tell_of_restores_after_it(sandbox: Sandbox) -> None:
    """They were done in a container that is gone. The restores it knows are told still."""
    point = sandbox.run("capture", asked_until=10, container_id="first")["point"]
    sandbox.run("restore", point=point, id="r1", asked_at=20, container_id="first")
    shutil.copytree(sandbox.store, checkpoint := sandbox.store.with_name("checkpoint"))
    sandbox.run("restore", point=point, id="r2", asked_at=30, container_id="first")
    shutil.rmtree(sandbox.store)
    checkpoint.rename(sandbox.store)

    # Saved after a run, whose end brings no time.
    saved = sandbox.run("capture", container_id="second")
    assert (_ended(saved), saved["heard"]) == (["r1"], {"since": 19, "until": 19})
    # That run may have been reserved before a restore in the first container, asked for at 41.
    for until, since in ((40, 40), (50, 50), (60, 50)):
        heard = sandbox.run("capture", asked_until=until, container_id="second")["heard"]
        assert heard == {"since": since, "until": until}


#: What a stored restore consists of in the release before restores had a time. It reads no other.
_EARLIER = ["id", "before", "halted", "now", "changes", "unequal", "unkept", "confirmed"]


@contextlib.contextmanager
def _earlier_release() -> Iterator[None]:
    """Have the program keep its list as the release before restores had a time did."""

    def save(store: Store, restores: list[ended.Ended]) -> None:
        kept = [item for item in restores[:-1] if not item.confirmed] + restores[-1:]
        store.set_state(
            ended._STATE, json.dumps([dataclasses.asdict(item) for item in kept[-8:]]).encode()
        )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ended, "_save", save)
        for name in ("hear", "ask"):
            patch.setattr(ended, name, lambda *_: None)
        patch.setattr(ended, "covered", lambda _store: None)
        yield


def _state(sandbox: Sandbox, name: str) -> bytes | None:
    store = Store(str(sandbox.store))
    try:
        return store.state(name)
    finally:
        store.close()


def test_an_earlier_release_can_read_what_this_one_stores(sandbox: Sandbox) -> None:
    """It fails for a field that it does not know, and with it every command."""
    sandbox.write("a", "1")
    point = sandbox.run("capture", asked_until=10)["point"]
    sandbox.write("a", "2")
    sandbox.run("restore", point=point, id="r1", asked_at=20)
    assert [list(item) for item in json.loads(_state(sandbox, "ended") or b"")] == [_EARLIER]
    sandbox.write("a", "3")
    _cut_short(sandbox, point, "r2", asked_at=30)
    pending = _state(sandbox, "pending") or b""
    assert re.fullmatch(rb"[0-9a-f]{16} r2", pending[32:])


@pytest.mark.parametrize("cut_short", [True, False])
def test_a_restore_that_an_earlier_release_did_is_not_called_undone(
    sandbox: Sandbox, cut_short: bool
) -> None:
    """After its host went back to that release and forward again."""
    sandbox.write("a", "1")
    point = sandbox.run("capture", asked_until=10)["point"]
    sandbox.write("a", "2")
    if cut_short:
        _cut_short(sandbox, point, "r1", asked_at=20)
    else:
        sandbox.run("restore", point=point, id="r1", asked_at=20)
    with _earlier_release():
        assert _ended(sandbox.run("capture")) == ["r1"]
        sandbox.run("restore", point=point, id="r2")
        sandbox.run("restore", point=point, id="r3")
    items = json.loads(_state(sandbox, "ended") or b"")
    with contextlib.closing(sqlite3.connect(sandbox.store / "db")) as database, database:
        # Those that it had told of.
        database.execute(
            "update state set value=? where name='ended'", [json.dumps(items[2:]).encode()]
        )

    told = sandbox.run("capture", asked_until=60)
    assert (_ended(told), told["heard"]) == (["r3"], {"since": 60, "until": 60})
    assert sandbox.run("capture", asked_until=70)["heard"] == {"since": 70, "until": 70}
    assert sandbox.run("capture", asked_until=80)["heard"] == {"since": 70, "until": 80}


@pytest.mark.parametrize("found_by", ["compare", "capture", "restore"])
def test_a_restore_that_was_given_up_is_not_done_anew(sandbox: Sandbox, found_by: str) -> None:
    """The page compares the files before it sends the request again."""
    sandbox.write("a", "1")
    sandbox.write("b", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    sandbox.write("b", "2")
    later = sandbox.state()
    _cut_short(sandbox, point, "r1")
    sandbox.write("a", "work since")
    state = sandbox.state()

    if found_by != "restore":
        sandbox.run(found_by, point=point)
    for _ in range(2):
        with pytest.raises(HistoryError) as stopped:
            sandbox.run("restore", point=point, id="r1")
        assert stopped.value.code == "unfinished_restore"
    before = stopped.value.before
    assert sandbox.state() == state
    (told,) = sandbox.run("capture")["ended_restores"]
    assert (told["id"], told["error"], told["before"]) == ("r1", "unfinished_restore", before)
    sandbox.run("restore", point=before)
    assert sandbox.state() == later


def test_a_restore_is_told_without_a_way_back_that_is_gone(sandbox: Sandbox) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    for name in ("done", "halted"):
        sandbox.write("a", name)
        if name == "done":
            sandbox.run("restore", point=point, id=name)
        else:
            _cut_short(sandbox, point, name)
            sandbox.write("a", "work since")
    sandbox.capture()
    # Dropped by the same capture that tells of them.
    sandbox.write("a", "3")
    told = sandbox.run("capture", most_points=1)["ended_restores"]
    assert [(item["id"], item["before"]) for item in told] == [("done", None), ("halted", None)]
    # There is nothing left to go back to, so it is done.
    point = sandbox.capture()
    sandbox.write("a", "4")
    sandbox.run("restore", point=point, id="halted")
    assert (sandbox.workspace / "a").read_text() == "3"


def test_a_file_lost_after_a_restore_was_given_up_costs_only_itself(sandbox: Sandbox) -> None:
    """The run after it appends to a large log, which the restore had only linked."""
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    log = sandbox.write("log", b"1" * LARGE)
    _cut_short(sandbox, point, "r1")
    with log.open("ab") as out:
        out.write(b"later")
    sandbox.write("a", "3")

    before = sandbox.run("capture")["interrupted_restore"]
    assert sandbox.run("compare", point=before)["left_alone"]["paths"] == ["log"]
    sandbox.run("restore", point=before)
    assert (sandbox.workspace / "a").read_text() == "2"
    assert log.read_bytes() == b"1" * LARGE + b"later"


def test_a_file_that_only_a_package_folder_keeps_costs_only_itself(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a full disk the store cannot copy a large file that a hard link still shares."""
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    model = sandbox.write("model", b"1" * (4 << 20))
    (sandbox.workspace / ".venv").mkdir()
    os.link(model, sandbox.workspace / ".venv" / "model")
    with monkeypatch.context() as patch:
        _SmallDisk(sandbox, patch, 3 << 20)
        done = sandbox.run("restore", point=point)
    assert (done["unequal"], done["unkept"], model.exists()) == ([], ["model"], False)
    sandbox.run("restore", point=done["before"])
    assert (sandbox.workspace / "a").read_text() == "2"


def test_what_a_restore_could_not_do_is_remembered(sandbox: Sandbox) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(restoring, "_apply", lambda *_args: None)
        done = sandbox.run("restore", point=point, id="r1")
    assert done["unequal"] == ["a"]
    assert sandbox.run("capture")["ended_restores"][0]["unequal"] == ["a"]


def test_a_store_remembers_a_few_restores_and_a_part_of_long_ones(sandbox: Sandbox) -> None:
    point = sandbox.capture()
    for number in range(12):
        for file in range(30):
            sandbox.write("/".join(["d" * 200] * 4 + [f"{file}"]), str(number))
        done = sandbox.run("restore", point=point, id=f"r{number}")
        assert len(done["goes"]["paths"]) == 30
    told = sandbox.run("capture")["ended_restores"]
    assert [item["id"] for item in told] == [f"r{number}" for number in range(4, 12)]
    assert all((item["goes"]["count"], len(item["goes"]["paths"])) == (30, 4) for item in told)


def test_an_answer_names_a_bounded_part_of_very_long_paths(sandbox: Sandbox) -> None:
    point = sandbox.capture()
    for number in range(150):
        sandbox.write("/".join(["d" * 200] * 4 + [f"{number}"]))
    goes = sandbox.run("compare", point=point)["goes"]
    assert goes["count"] == 150
    assert 50 < len(goes["paths"]) < 70


def test_work_done_after_an_interrupted_restore_is_not_undone(sandbox: Sandbox) -> None:
    """A run may go ahead without its restore point, on the mix that the restore left."""
    sandbox.write("a", "1")
    sandbox.write("b", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    sandbox.write("b", "2")
    later = sandbox.state()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(restoring, "_apply", _killed)
        with pytest.raises(KeyboardInterrupt):
            sandbox.run("restore", point=point)
    sandbox.write("a", "work of a run")
    state = sandbox.state()

    answer = sandbox.run("capture")

    assert sandbox.state() == state
    assert answer["finished_restore"] is None
    sandbox.run("restore", point=answer["interrupted_restore"])
    assert sandbox.state() == later


def test_a_program_that_keeps_a_replaced_file_open_cannot_change_the_history(
    sandbox: Sandbox,
) -> None:
    """A server's log, for example. The store has the file it writes to, for lack of a copy."""
    point = sandbox.capture()
    with sandbox.write("log", b"1" * LARGE).open("ab") as log:
        done = sandbox.run("restore", point=point)
        log.write(b"later")
        log.flush()
    sandbox.run("restore", point=done["before"])
    assert (sandbox.workspace / "log").read_bytes() == b"1" * LARGE


def test_a_file_written_to_while_it_is_saved_costs_only_itself(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    with sandbox.write("log", b"1" * LARGE).open("ab") as log:
        real = restoring._apply

        def apply(*args: Any) -> None:
            log.write(b"later")
            log.flush()
            real(*args)

        with monkeypatch.context() as patch:
            patch.setattr(restoring, "_apply", apply)
            done = sandbox.run("restore", point=point)
    assert done["unkept"] == ["log"]
    sandbox.run("restore", point=done["before"])
    assert (sandbox.workspace / "a").read_text() == "2"


def test_a_restore_given_up_shares_no_file_with_the_workspace(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("large", b"1" * LARGE)
    point = sandbox.capture()
    (sandbox.workspace / "large").unlink()
    other = sandbox.write("other", b"2" * LARGE)
    with monkeypatch.context() as patch:
        patch.setattr(restoring, "_apply", _killed)
        with pytest.raises(KeyboardInterrupt):
            sandbox.run("restore", point=point)
    for kept in (sandbox.store / "large").iterdir():
        if kept.stat().st_nlink == 1:
            kept.write_bytes(b"3" * LARGE)
    with pytest.raises(HistoryError):
        sandbox.capture()
    assert other.stat().st_nlink == 1


def test_a_time_no_clock_says_does_not_stop_the_history(sandbox: Sandbox) -> None:
    file = sandbox.write("a", "1")
    os.utime(file, ns=(0, 10**19))
    if file.stat().st_mtime_ns < 1 << 63:
        pytest.skip("this filesystem has no such times")
    point = sandbox.capture()
    sandbox.write("a", "2")
    sandbox.run("restore", point=point)
    assert file.read_text() == "1"


def test_a_file_that_a_kept_folder_replaced_is_not_said_to_return(sandbox: Sandbox) -> None:
    sandbox.write("thing", "1")
    point = sandbox.capture()
    (sandbox.workspace / "thing").unlink()
    sandbox.write("thing/node_modules/x", "1")
    for command in ("compare", "restore"):
        answer = sandbox.run(command, point=point)
        assert answer["returns"]["count"] == 0
        assert answer["left_alone"]["paths"] == ["thing", "thing/node_modules"]


def test_a_file_something_keeps_writing_is_not_said_to_be_restored(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    real = restoring._apply

    def apply(*args: Any) -> None:
        real(*args)
        monkeypatch.setattr(
            tree.Workspace, "read_small", lambda _self, _path: tree.LeftOut.CHANGING
        )

    monkeypatch.setattr(restoring, "_apply", apply)
    assert sandbox.run("restore", point=point)["unequal"] == ["a"]
    assert file.read_text() == "1"


def test_two_files_of_the_same_contents_never_become_one(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("one", b"1" * LARGE)
    sandbox.write("two", b"1" * LARGE)
    point = sandbox.capture()
    for name in ("one", "two"):
        (sandbox.workspace / name).unlink()
    state = sandbox.state()
    with monkeypatch.context() as patch:
        patch.setattr(Store, "_copy", _full)
        with pytest.raises(OSError, match="No space"):
            sandbox.run("restore", point=point)
    assert sandbox.state() == state
    sandbox.run("restore", point=point)
    assert (sandbox.workspace / "one").stat().st_nlink == 1


def test_a_store_on_another_filesystem_changes_nothing(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    sandbox.write("b", "2")
    state = sandbox.state()
    real = os.rename

    def rename(source: str, target: str, **kwargs: Any) -> None:
        if kwargs:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real(source, target)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(HistoryError) as refused:
        sandbox.run("restore", point=point)
    assert refused.value.code == "unsupported"
    assert sandbox.state() == state


def _bug(*_args: object, **_kwargs: object) -> None:
    raise ValueError("not foreseen")


@pytest.mark.parametrize("failure", [_full, _bug])
def test_an_error_half_way_names_the_point_that_puts_everything_back(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, failure: Any
) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("a", "2")
    later = sandbox.state()
    with monkeypatch.context() as patch:
        patch.setattr(restoring, "_move", failure)
        with pytest.raises(HistoryError) as stopped:
            sandbox.run("restore", point=point)
    assert (stopped.value.code, bool(stopped.value.before)) == ("unfinished_restore", True)
    sandbox.run("restore", point=stopped.value.before)
    assert sandbox.state() == later


def test_a_restore_that_began_to_change_files_is_not_stopped_by_the_time(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    point, before = sandbox.capture(), sandbox.state()
    sandbox.write("a", "2")
    real = restoring._apply

    def late(workspace: tree.Workspace, *args: Any) -> None:
        # An hour passes, on the clock that the limit goes by.
        clock = SimpleNamespace(monotonic=lambda: time.monotonic() + 3600)
        monkeypatch.setattr(tree, "time", clock)
        real(workspace, *args)

    monkeypatch.setattr(restoring, "_apply", late)
    sandbox.run("restore", point=point, limits={"seconds": 60})
    assert sandbox.state() == before


def test_a_folder_that_cannot_be_changed_stops_a_restore_before_it_starts(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("mine/a", "1")
    sandbox.write("mine/too/a", "1")
    sandbox.write("b", "1")
    point, before = sandbox.capture(), sandbox.state()
    sandbox.write("mine/a", "2")
    sandbox.write("mine/too/a", "2")
    sandbox.write("b", "2")
    (sandbox.workspace / "mine/too").chmod(0o555)
    (sandbox.workspace / "mine").chmod(0o555)
    changed = sandbox.state()

    user = os.geteuid()
    with monkeypatch.context() as patch:
        # As if an agent owned it. The store itself was checked when it was opened.
        opened = Store(str(sandbox.store))
        folder = tree.Workspace(str(sandbox.workspace), threads=1, limits=tree.Limits())
        patch.setattr(os, "geteuid", lambda: user + 1)
        with pytest.raises(HistoryError) as refused:
            restoring.restore(opened, folder, point)
        folder.close()
        opened.close()
    assert (refused.value.code, refused.value.path) == ("not_writable", "mine")
    assert refused.value.closed == {user: ["mine", "mine/too"]}
    assert sandbox.state() == changed

    sandbox.run("restore", point=point)
    assert sandbox.state() == before
    assert stat.S_IMODE((sandbox.workspace / "mine").stat().st_mode) == 0o555


def test_an_answer_names_as_many_closed_folders_as_it_has_room_for(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    odd = os.fsdecode(b"\xff")
    closed = {11001: [f"{odd}{number:04}" for number in range(100)], 0: ["root"]}

    def refuse(_request: object) -> None:
        raise HistoryError("not_writable", "m", path="root", closed=closed)

    monkeypatch.setattr(program, "run", refuse)
    monkeypatch.setattr(program, "_CLOSED_CHARACTERS", 200)
    assert program.main(["{}"]) == 1
    answer = json.loads(capsys.readouterr().out)
    # Each name is as it was, though it is not UTF-8.
    assert answer["closed"] == {"11001": closed[11001][:7], "0": ["root"]}


def test_nothing_outside_the_workspace_is_read_through_a_link(sandbox: Sandbox) -> None:
    secret = sandbox.workspace.parent / "secret"
    secret.mkdir()
    (secret / "key").write_text("s3cret")
    root = os.open(sandbox.workspace, os.O_RDONLY)
    (sandbox.workspace / "link").symlink_to(secret)
    try:
        for path in ("link", "link/key", "../secret/key", "/etc/passwd"):
            with pytest.raises(OSError):
                open_beneath(root, path, os.O_RDONLY)
    finally:
        os.close(root)


def test_a_member_swapping_a_folder_for_a_link_reaches_nothing(sandbox: Sandbox) -> None:
    """While it swaps, points are made and restored, and what is outside stays as it was."""
    outside = sandbox.workspace.parent / "outside"
    outside.mkdir()
    for number in range(20):
        (outside / f"f{number}").write_text("s3cret")
        sandbox.write(f"folder/f{number}", "1")
    kept = {path.name: path.read_text() for path in outside.iterdir()}
    folder, aside = sandbox.workspace / "folder", sandbox.workspace.parent / "aside"
    done = threading.Event()

    def swap() -> None:
        while not done.is_set():
            try:
                folder.rename(aside)
                folder.symlink_to(outside)
                folder.unlink()
                aside.rename(folder)
            except OSError:
                # A restore made the folder again meanwhile.
                with contextlib.suppress(OSError):
                    if aside.exists():
                        shutil.rmtree(folder, ignore_errors=True)
                        folder.unlink(missing_ok=True)

    swapper = threading.Thread(target=swap)
    swapper.start()
    try:
        point = sandbox.capture()
        for number in range(30):
            sandbox.write("other", str(number))
            sandbox.run("restore", point=point, threads=4)
    finally:
        done.set()
        swapper.join()
    assert {path.name: path.read_text() for path in outside.iterdir()} == kept
    # Any contents read through the link would be in the store.
    assert b"s3cret" not in (sandbox.store / "db").read_bytes()


def test_a_fifo_or_a_growing_file_cannot_hold_a_capture(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = sandbox.write("log", b"x" * LARGE)
    small = sandbox.write("small", "1")
    real = os.fstat

    def growing(opened: int) -> os.stat_result:
        name = os.readlink(f"/proc/self/fd/{opened}")
        if name in (str(log), str(small)):
            with open(name, "ab") as out:
                out.write(b"x")
        return real(opened)

    monkeypatch.setattr(os, "fstat", growing)
    point = sandbox.capture()
    monkeypatch.undo()
    assert sandbox.run("compare", point=point)["left_alone"]["paths"] == ["log", "small"]

    # Swapped for a FIFO after the scan saw a file.
    folder = tree.Workspace(str(sandbox.workspace), threads=1, limits=tree.Limits())
    small.unlink()
    os.mkfifo(small)
    assert folder.read_small("small") is tree.LeftOut.CHANGING
    folder.close()


def test_a_comparison_leaves_alone_a_large_file_it_may_not_read(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    sandbox.write("database", b"1" * LARGE)
    real = tree.open_beneath

    def refused(root: int, path: str, *args: Any) -> int:
        if path == "database":
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(root, path, *args)

    monkeypatch.setattr(tree, "open_beneath", refused)
    found = sandbox.run("compare", point=point)
    assert (found["goes"]["count"], found["left_alone"]["paths"]) == (0, ["database"])
    assert sandbox.run("restore", point=point)["left_alone"]["paths"] == ["database"]


def test_limits_stop_a_capture(sandbox: Sandbox) -> None:
    for number in range(5):
        sandbox.write(f"f{number}", b"x" * 1000)
    point = sandbox.capture()
    sandbox.write("more", b"y" * 5000)
    for limits in ({"most_bytes": 4000}, {"limits": {"entries": 3}}):
        with pytest.raises(HistoryError) as stopped:
            sandbox.run("capture", **limits)
        assert stopped.value.code == "too_large"
    with pytest.raises(HistoryError) as stopped:
        sandbox.run("capture", limits={"seconds": -1})
    assert stopped.value.code == "timed_out"
    assert _points(sandbox) == [point]
    sandbox.run("restore", point=point)
    assert not (sandbox.workspace / "more").exists()


def test_a_capture_out_of_time_makes_the_next_one_shorter(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(1000):
        sandbox.write(f"f{number}", str(number))
    time.sleep(0.05)
    calls = 0

    def require_time(_self: tree.Workspace) -> None:
        nonlocal calls
        calls += 1
        if calls > 2:  # The scan and the first batch pass.
            raise HistoryError("timed_out", "")

    with monkeypatch.context() as patch:
        patch.setattr(tree.Workspace, "require_time", require_time)
        with pytest.raises(HistoryError):
            sandbox.capture()
    assert sandbox.run("capture")["read"] == 1000 - 512


def test_old_points_go_and_their_room_comes_back(sandbox: Sandbox) -> None:
    rnd = random.Random(1)
    points = []
    for _ in range(8):
        sandbox.write("large", rnd.randbytes(LARGE * 2))
        sandbox.write("small", rnd.randbytes(1000))
        points.append(sandbox.capture(most_bytes=LARGE * 9))
    kept = _points(sandbox)
    assert kept == points[-4:]
    assert len(os.listdir(sandbox.store / "large")) == 4
    with pytest.raises(HistoryError) as gone:
        sandbox.run("restore", point=points[0])
    assert gone.value.code == "unknown_point"
    # Contents of the present state were deleted with its points: the next capture reads it anew.
    sandbox.run("forget", points=kept)
    assert os.listdir(sandbox.store / "large") == []
    with contextlib.closing(sqlite3.connect(sandbox.store / "db")) as database:
        for table in ("content", "folder", "point"):
            assert database.execute(f"select count(*) from {table}").fetchone() == (0,)
    point, state = sandbox.capture(), sandbox.state()
    (sandbox.workspace / "large").unlink()
    sandbox.run("restore", point=point)
    assert sandbox.state() == state


def test_the_point_a_copy_goes_to_outlives_the_capture_before_it(sandbox: Sandbox) -> None:
    sandbox.write("deleted later", b"1" * LARGE * 2)
    wanted = sandbox.capture()
    (sandbox.workspace / "deleted later").unlink()
    others = []
    for number in range(10):
        sandbox.write("small", str(number))
        others.append(sandbox.capture())
    sandbox.write("new", b"2" * LARGE * 3)

    latest = sandbox.capture(most_bytes=LARGE * 4, keep=wanted)

    assert _points(sandbox) == [wanted, *others, latest], "the others fit without it"
    sandbox.run("restore", point=wanted)
    assert (sandbox.workspace / "deleted later").read_bytes() == b"1" * LARGE * 2
    # The next run's capture keeps to the limit again.
    sandbox.capture(most_bytes=LARGE * 4)
    assert sandbox.run("forget", points=[])["bytes"] <= LARGE * 4
    assert latest not in _points(sandbox), "it is too large beside what was restored"
    assert {wanted, *others} <= set(_points(sandbox))


@pytest.mark.parametrize("size", [LARGE * 7, LARGE * 9])
def test_undoing_a_run_that_wrote_a_very_large_file_keeps_the_earlier_points(
    sandbox: Sandbox, size: int
) -> None:
    limits = {"most_bytes": LARGE * 8, "most_points": 20}
    points = []
    for number in range(4):
        sandbox.write(f"f{number}", bytes([number]) * (LARGE // 2))
        points.append(sandbox.capture(**limits))
    sandbox.write("dataset", b"x" * size)
    done = sandbox.run("restore", point=points[-1])
    sandbox.write("next", "x")
    latest = sandbox.capture(**limits)
    assert _points(sandbox) == [*points, done["now"], latest]


@pytest.mark.parametrize("seed", range(16))
def test_a_point_that_is_kept_costs_no_other_its_place(sandbox: Sandbox, seed: int) -> None:
    rnd = random.Random(seed)
    names = ["a", "b", "c", "d"]
    points = []
    for _ in range(rnd.randint(3, 12)):
        for name in rnd.sample(names, rnd.randint(1, 2)):
            if rnd.random() < 0.3:
                (sandbox.workspace / name).unlink(missing_ok=True)
            else:
                sandbox.write(name, rnd.randbytes(rnd.choice([100, LARGE, LARGE * 2])))
        point = sandbox.capture(most_points=100)
        if point not in points:
            points.append(point)
    limits = {"most_points": rnd.choice([3, 8, 100]), "most_bytes": LARGE * 8}
    keep = rnd.choice(points)
    before = sandbox.store.with_name("before")
    shutil.copytree(sandbox.store, before)
    sandbox.capture(**limits)
    without = _points(sandbox)
    shutil.rmtree(sandbox.store)
    before.rename(sandbox.store)

    sandbox.capture(**limits, keep=keep)

    assert {*without, keep} <= set(_points(sandbox))
    # What it exceeds the limit by is that point.
    assert sandbox.run("forget", points=[keep])["bytes"] <= LARGE * 8


def test_a_damaged_history_is_not_thrown_away_with_the_point_to_keep(sandbox: Sandbox) -> None:
    sandbox.write("a", "1")
    point = sandbox.capture()
    (sandbox.store / "db").write_bytes(b"not a database" * 100)
    with pytest.raises(HistoryError) as damaged:
        sandbox.capture(keep=point)
    assert damaged.value.code == "damaged"
    assert sandbox.run("capture")["restarted"] is True


def test_a_large_run_does_not_end_the_history_after_it(sandbox: Sandbox) -> None:
    for number in range(3):
        sandbox.write("large", bytes([number]) * LARGE * 2)
        latest = sandbox.capture(most_bytes=LARGE * 5)
    sandbox.write("too large", b"x" * LARGE * 4)
    with pytest.raises(HistoryError) as stopped:
        sandbox.capture(most_bytes=LARGE * 5)
    assert stopped.value.code == "too_large"
    # What was there before stays, and what did not fit takes no room.
    assert latest in _points(sandbox)
    assert len(os.listdir(sandbox.store / "large")) == 2
    (sandbox.workspace / "too large").unlink()
    (sandbox.workspace / "large").unlink()
    sandbox.write("small", "1")
    assert sandbox.capture(most_bytes=LARGE * 2) in _points(sandbox)


def test_more_points_than_the_limit_are_trimmed(sandbox: Sandbox) -> None:
    for number in range(30):
        sandbox.write("a", str(number))
        sandbox.capture(most_points=8)
        assert len(_points(sandbox)) <= 10
    assert len(_points(sandbox)) >= 8


def test_a_damaged_history_starts_again_and_never_restores_wrong_contents(
    sandbox: Sandbox,
) -> None:
    sandbox.write("large", b"1" * LARGE)
    sandbox.write("copy", b"1" * LARGE)
    time.sleep(0.05)
    point = sandbox.capture()
    (sandbox.workspace / "large").unlink()
    state = sandbox.state()
    kept = next((sandbox.store / "large").iterdir())
    kept.write_bytes(b"2" * LARGE)
    with pytest.raises(HistoryError) as damaged:
        sandbox.run("restore", point=point)
    assert damaged.value.code == "damaged"
    assert sandbox.state() == state
    # A capture that meets the same contents keeps them anew, and the old point is whole again.
    sandbox.capture()
    sandbox.run("restore", point=point)
    assert (sandbox.workspace / "large").read_bytes() == b"1" * LARGE

    (sandbox.store / "db").write_bytes(b"not a database" * 100)
    with pytest.raises(HistoryError):
        sandbox.run("compare", point=point)
    assert sandbox.run("capture")["restarted"] is True


def test_only_one_command_runs_at_a_time(sandbox: Sandbox) -> None:
    sandbox.capture()
    held = Store(str(sandbox.store))
    try:
        with pytest.raises(HistoryError) as busy:
            sandbox.capture()
        assert busy.value.code == "busy"
    finally:
        held.close()


def test_a_store_others_can_enter_is_refused(sandbox: Sandbox) -> None:
    sandbox.store.mkdir(mode=0o755)
    with pytest.raises(HistoryError) as refused:
        sandbox.capture()
    assert refused.value.code == "unsupported"


def _pythons() -> list[str]:
    """This interpreter, and Python 3.11, the sandbox image's, where there is one."""
    older = shutil.which("python3.11")
    return [sys.executable, *([older] if older else [])]


@pytest.mark.parametrize("python", _pythons())
def test_the_command_line_answers_in_json(sandbox: Sandbox, python: str) -> None:
    sandbox.write("a", "1")
    os.close(os.open(os.fsencode(sandbox.workspace) + b"/bad\xff", os.O_CREAT, 0o644))

    def call(**request: Any) -> tuple[int, dict[str, Any]]:
        request |= {"workspace": str(sandbox.workspace), "store": str(sandbox.store)}
        start = (
            f"import sys; sys.path[:0] = {[str(BACKEND), str(BACKEND.parents[1])]!r}; "
            # Its flush waits for all that this machine writes, which can take minutes.
            "from tests.support.disk_waits import skip_disk_waits; skip_disk_waits(); "
            "from cloud_agent_host.workspace_history.program import main; "
            "sys.exit(main(sys.argv[1:]))"
        )
        done = subprocess.run(
            [python, "-I", "-c", start, json.dumps(request)], capture_output=True, text=True
        )
        assert done.stderr == ""
        return done.returncode, json.loads(done.stdout)

    status, answer = call(command="capture", threads=4)
    assert (status, answer["files"]) == (0, 2)
    for path in sandbox.workspace.iterdir():
        path.unlink()
    status, preview = call(command="compare", point=answer["point"])
    assert (status, preview["returns"]["paths"]) == (0, ["a", "bad�"])
    assert call(command="restore", point="gone")[1]["error"] == "unknown_point"
    assert call(command="restore", point=answer["point"])[0] == 0
    assert len(list(sandbox.workspace.iterdir())) == 2


def test_a_command_ends_itself_when_nobody_waits_for_it_any_more(tmp_path: Path) -> None:
    script = (
        "import json, sys, time\n"
        "from cloud_agent_host.workspace_history import program\n"
        "program.run = lambda _request: time.sleep(60)\n"
        "program.main([json.dumps({'ends_after': 1})])\n"
    )
    began = time.monotonic()
    done = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, capture_output=True)
    assert done.returncode == -signal.SIGALRM
    assert done.stdout == b""
    assert time.monotonic() - began < 30
