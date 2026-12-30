"""A freeze of the workspace's writers beside a program that is stopped while it starts another.

``vfork`` holds the parent in the kernel until the child runs its own program or ends. If the child
is stopped before that, the parent shows the state ``D`` for as long as the child is stopped, and
its own stop only waits for it. dash, make and Python's ``subprocess`` start programs so.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host.container import chat_sandbox_writers as writers
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import ACTIVATION_TMPFS
from cloud_agent_host.container.sandbox import ContainerBackend

if TYPE_CHECKING:
    from collections.abc import Iterator

_SPEC = ChatSandboxSpec(
    thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="claude-code"
)
_WAIT_S = 20.0

#: Starts a child that stops before it runs a program, and writes one byte once ``vfork`` returns.
_PROGRAM = """
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <string.h>
#include <unistd.h>

static const char *path;

static void *start(void *unused) {
    if (vfork() == 0) { kill(getpid(), SIGSTOP); _exit(0); }
    int file = open(path, O_WRONLY | O_APPEND);
    if (write(file, "x", 1) != 1) return NULL;
    for (;;) pause();
}

static void *idle(void *unused) { for (;;) pause(); }

int main(int argc, char **argv) {
    pthread_t thread;
    path = argv[1];
    if (strcmp(argv[2], "threads") == 0) {
        if (pthread_create(&thread, NULL, start, NULL)) return 1;
        idle(NULL);
    }
    start(NULL);
}
"""


@pytest.fixture(scope="module")
def program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    compiler = shutil.which("cc")
    if sys.platform != "linux" or compiler is None:
        pytest.skip("needs Linux and a C compiler")
    folder = tmp_path_factory.mktemp("vfork")
    (folder / "starts.c").write_text(_PROGRAM)
    subprocess.run(
        [compiler, "-pthread", str(folder / "starts.c"), "-o", str(folder / "starts")],
        capture_output=True,
        check=True,
        timeout=60,
    )
    return folder / "starts"


def _states(pid: int) -> set[str]:
    return {
        stat.read_text().rsplit(") ", 1)[1].split()[0]
        for stat in Path(f"/proc/{pid}/task").glob("*/stat")
    }


def _wait_for(true: Any, what: str) -> None:
    ends_at = time.monotonic() + _WAIT_S
    while not true():
        assert time.monotonic() < ends_at, what
        time.sleep(0.005)


class _Starting:
    """A program in the middle of ``vfork``, its stopped child, and freezes of only these two."""

    def __init__(self, program: Path, folder: Path, kind: str) -> None:
        self.folder = folder
        self.written = folder / "written"
        self.written.touch()
        self.process = subprocess.Popen(
            [str(program), str(self.written), kind], start_new_session=True
        )
        self.parent = self.process.pid
        _wait_for(lambda: "D" in _states(self.parent), "the program did not start another")
        [self.child] = [
            int(status.parent.name)
            for status in Path("/proc").glob("[0-9]*/status")
            if f"\nPPid:\t{self.parent}\n" in _read(status)
        ]
        _wait_for(lambda: _states(self.child) == {"T"}, "the child did not stop")
        self.manager = ChatSandboxManager(
            ContainerBackend(image="img", uid=os.getuid(), gid=os.getgid())
        )

    def exec_capture(self, _spec: Any, argv: list[str], **asked: Any) -> Any:
        """Run a script of the freeze here, where it may see these two processes only."""
        command = list(argv)
        own = f"/proc/{self.parent} /proc/{self.child}"
        command[2] = command[2].replace("/proc/[0-9]*", own)
        assert "/proc/[0-9]*" not in command[2]
        return subprocess.run(
            [each.replace(ACTIVATION_TMPFS, str(self.folder)) for each in command],
            input=asked.get("input_bytes"),
            capture_output=True,
            timeout=30,
            check=False,
        )

    def freeze(self) -> tuple[str, set[int], set[int]]:
        """The manifest, and whom it names as stopped by the freeze and as stopped before."""
        manifest = self.manager.freeze_shared_writers(_SPEC, slot_ids=[], token="a" * 32)
        frozen, before = writers.parse_frozen_processes(
            (self.folder / Path(manifest).name).read_bytes(), allowed_uids={os.getuid()}
        )
        return manifest, {pid for pid, *_ in frozen}, {pid for pid, *_ in before}

    def thaw(self, manifest: str) -> None:
        self.manager.thaw_shared_writers(_SPEC, slot_ids=[], manifest=manifest)

    def let_child_go(self) -> None:
        os.kill(self.child, signal.SIGCONT)

    def is_stopped_unwritten(self) -> bool:
        """Whether the parent stopped as ``vfork`` returned, before it did anything."""
        _wait_for(lambda: "D" not in _states(self.parent), "vfork did not return")
        time.sleep(0.2)
        return _states(self.parent) == {"T"} and not self.written.read_bytes()

    def end(self) -> None:
        os.killpg(self.parent, signal.SIGKILL)
        self.process.wait()


def _read(path: Path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ""


@pytest.fixture(params=["one thread", "threads"])
def starting(
    request: pytest.FixtureRequest,
    program: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[_Starting]:
    starting = _Starting(program, tmp_path, request.param)
    monkeypatch.setattr(starting.manager, "operation_writer_uids", lambda _spec: [])
    monkeypatch.setattr(starting.manager.commands, "exec_capture", starting.exec_capture)
    yield starting
    starting.end()


def test_a_program_stopped_in_vfork_is_frozen_and_writes_nothing_until_the_thaw(
    starting: _Starting,
):
    manifest, frozen, before = starting.freeze()
    assert (frozen, before) == ({starting.parent}, {starting.child})

    # Even without its child to wait for, it does nothing.
    starting.let_child_go()
    assert starting.is_stopped_unwritten()

    starting.thaw(manifest)
    _wait_for(starting.written.read_bytes, "the program did not go on")


def test_a_paused_terminal_stopped_in_vfork_can_be_frozen_and_stays_paused(starting: _Starting):
    os.killpg(starting.parent, signal.SIGSTOP)

    manifest, frozen, before = starting.freeze()
    assert (frozen, before) == (set(), {starting.parent, starting.child})
    starting.thaw(manifest)

    starting.let_child_go()
    assert starting.is_stopped_unwritten()


_STOP = "0000000000040000"
_NONE = "0000000000000000"


@pytest.mark.parametrize(
    ("tasks", "pending", "expected"),
    [
        ([("D", "kernel_clone")], _STOP, "stopped"),
        ([("D", "wait_for_vfork_done")], _STOP, "stopped"),
        ([("D", "kernel_clone")], "00000000000440a0", "stopped"),
        # The stop is not on its way: the program would go on with its child.
        ([("D", "kernel_clone")], _NONE, "running"),
        ([("D", "kernel_clone")], "00000000000b0000", "running"),
        # A thread that stopped took the signal for the whole process.
        ([("T", "do_signal_stop"), ("D", "kernel_clone")], _NONE, "stopped"),
        ([("S", "pipe_read"), ("D", "kernel_clone")], _STOP, "running"),
        # Any other wait can be a write that ends later.
        ([("D", "io_schedule")], _STOP, "running"),
        ([("T", "do_signal_stop"), ("D", "io_schedule")], _NONE, "running"),
        ([("S", "kernel_clone")], _STOP, "running"),
        # The kernel does not say.
        ([("D", "0")], _STOP, "running"),
        ([("D", None)], _STOP, "running"),
    ],
)
def test_only_a_vfork_with_a_stop_on_its_way_counts_as_stopped(
    tmp_path: Path, tasks: list[tuple[str, str | None]], pending: str, expected: str
):
    process = tmp_path / "100"
    for tid, (state, waits_in) in enumerate(tasks, 100):
        task = process / "task" / str(tid)
        task.mkdir(parents=True)
        (task / "stat").write_text(f"{tid} (a program) {state} 1\n")
        if waits_in is not None:
            (task / "wchan").write_text(waits_in)
    (process / "status").write_text(f"Threads:\t{len(tasks)}\nShdPnd:\t{pending}\n")

    answer = subprocess.run(
        ["/bin/sh", "-c", writers.TASK_STATE_SCRIPT + 'writer_state "$1"', "sh", str(process)],
        capture_output=True,
        check=True,
        timeout=20,
    )

    assert (answer.stdout, answer.stderr) == (expected.encode(), b"")
