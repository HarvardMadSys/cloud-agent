"""The program that saves and restores a sandbox's workspace, on real files."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import mmap
import os
import random
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from cloud_agent_host.workspace_history import program, restoring, store as store_module, tree
from cloud_agent_host.workspace_history.guest_files import HistoryError, open_beneath
from cloud_agent_host.workspace_history.store import LARGE, Store

BACKEND = Path(__file__).resolve().parents[2] / "apps/backend"


class Sandbox:
    """A workspace with its history."""

    def __init__(self, base: Path) -> None:
        self.workspace = base / "workspace"
        self.store = base / "store"
        self.workspace.mkdir()

    def run(self, command: str, **request: Any) -> dict[str, Any]:
        base = {"command": command, "workspace": str(self.workspace), "store": str(self.store)}
        return program.run({**base, **request})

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


@pytest.mark.parametrize("seed", range(12))
@pytest.mark.parametrize("threads", [1, 4])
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


def test_changes_that_leave_no_trace_in_a_files_times_are_seen(sandbox: Sandbox) -> None:
    file = sandbox.write("tick", "0000")
    for number in range(20):
        file.write_text(f"{number:04}")
        before = sandbox.capture()
        file.write_text(f"{number + 5000:04}")
        assert sandbox.capture() != before

    file = sandbox.write("mapped", b"a" * 4096)
    with file.open("r+b") as opened, mmap.mmap(opened.fileno(), 4096) as shared:
        shared[0] = 1
        for number in range(5):
            before = sandbox.capture()
            time.sleep(0.03)
            shared[1] = number + 10
            assert sandbox.capture() != before


def test_a_write_in_the_same_tick_as_the_reading_is_seen(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Such a file has the times of the one that was read, so only distrusting them helps."""
    file = sandbox.write("a", "0000")
    real = tree.Workspace.read_small

    def read_between_writes(self: tree.Workspace, path: str) -> Any:
        for _ in range(1000):
            file.write_text("read")
            before = file.stat()
            result = real(self, path)
            file.write_text("late")
            after = file.stat()
            if before.st_ctime_ns == after.st_ctime_ns and before.st_mtime_ns == after.st_mtime_ns:
                return result
        pytest.skip("this filesystem's clock is too fine")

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
sys.path.insert(0, sys.argv[2])
from cloud_agent_host.workspace_history import program
from cloud_agent_host.workspace_history.store import Store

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
program.run(json.loads(sys.argv[3]))
"""


def _killed_at(step: int, sandbox: Sandbox, command: str, **request: Any) -> bool:
    """Whether the command was killed at ``step``; it needs fewer steps otherwise."""
    request |= {"command": command}
    request |= {"workspace": str(sandbox.workspace), "store": str(sandbox.store)}
    done = subprocess.run(
        [sys.executable, "-c", _KILLED, str(step), str(BACKEND), json.dumps(request)]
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
        if not _killed_at(step, sandbox, "capture", most_bytes=LARGE + 1, fewest_points=1):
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
    monkeypatch.setattr(store_module, "_copy", _full)
    done = sandbox.run("restore", point=point)
    assert sandbox.state() == before
    back = sandbox.run("restore", point=done["before"])
    assert sandbox.state() == filled
    # It had to give its only copy back, so there is no point of this state.
    assert back["now"] is None
    monkeypatch.undo()
    again = sandbox.capture()
    (sandbox.workspace / "filler").unlink()
    sandbox.run("restore", point=again)
    assert sandbox.state() == filled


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
        patch.setattr(store_module, "_copy", _full)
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

    assert failed.value.code == "unfinished_restore"
    assert failed.value.before is not None
    sandbox.capture()
    sandbox.write("more", "1")
    sandbox.run("restore", point=failed.value.before)
    assert sandbox.state() == later


def test_a_folder_that_cannot_be_changed_stops_a_restore_before_it_starts(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.write("mine/a", "1")
    sandbox.write("b", "1")
    point, before = sandbox.capture(), sandbox.state()
    sandbox.write("mine/a", "2")
    sandbox.write("b", "2")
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
    assert sandbox.state() == changed

    sandbox.run("restore", point=point)
    assert sandbox.state() == before
    assert stat.S_IMODE((sandbox.workspace / "mine").stat().st_mode) == 0o555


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
            f"import sys; sys.path.insert(0, {str(BACKEND)!r}); "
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
