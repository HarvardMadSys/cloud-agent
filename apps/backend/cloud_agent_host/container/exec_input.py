"""Input for a command on Kata, whose output would be lost once its input ends.

Kata's shim keeps one "closed" mark for all three streams of an exec
(https://github.com/kata-containers/kata-containers/issues/13640). Once Docker passes on the end of
the input, the shim reads neither output any more: what the command wrote first arrives and the rest
is lost, and a command that writes more than the pipes hold never ends.

An input that ends empty is worse: when it ends while the command is being started, the shim holds
its lock until that command ends by itself. No call into the sandbox answers then, not even its
removal, and Docker removes no image meanwhile. A command without input gets none attached.

So the end of the input is never passed on. The host leaves its side open until both outputs have
ended, and says at the start how many bytes there are. :data:`LAUNCHER` takes that many and becomes
the command, whose own input then ends as usual.
"""

from __future__ import annotations

import mmap
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import BinaryIO

#: Input up to this size is taken whole before the command starts; more goes through a pipe.
WHOLE_INPUT_BYTES = 1024 * 1024

#: ``argv``: the input's size, :data:`WHOLE_INPUT_BYTES`, then the command.
#:
#: The command keeps this process's PID and has neither a parent nor a child from here: a reap of its
#: user would end those, and with them the command. It gives up when no input comes, as after the end
#: of the host's side: the shim's lock is free again then. Input that is taken whole needs no other
#: process, so it also reaches a command in a sandbox that has none left. A pipe is filled by a
#: process of its own, which closes the outputs so that they end with the command.
LAUNCHER = r"""
import os, select, signal, sys

size, whole, command = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]


def move(target):
    left = size
    while left:
        piece = os.read(0, min(left, 1 << 16))
        if not piece:
            return False
        left -= len(piece)
        while piece:
            piece = piece[os.write(target, piece):]
    return True


if not select.select([0], [], [], 30)[0]:
    sys.exit("the command's input did not arrive")
if size <= whole:
    source = os.memfd_create("input")
    if not move(source):
        sys.exit("the command's input did not arrive whole")
    os.lseek(source, 0, os.SEEK_SET)
else:
    source, target = os.pipe()
    child = os.fork()
    if not child:
        if os.fork():
            os._exit(0)
        try:
            os.close(1)
            os.close(2)
            os.close(source)
            move(target)
        except OSError:
            pass
        os._exit(0)
    os.close(target)
    os.waitpid(child, 0)
os.dup2(source, 0)
# Python ignores these, which a program it becomes would inherit.
signal.signal(signal.SIGPIPE, signal.SIG_DFL)
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
# As docker exec gave it: Python's start may have added to os.environ (PEP 538).
with open("/proc/self/environ", "rb") as handle:
    environment = dict(e.split(b"=", 1) for e in handle.read().split(b"\0") if b"=" in e)
try:
    os.execvpe(command[0], command, environment)
except OSError as error:
    print(f"{command[0]}: {error.strerror}", file=sys.stderr, flush=True)
    os._exit(127 if isinstance(error, FileNotFoundError) else 126)
"""


def with_counted_input(argv: Sequence[str], size: int) -> list[str]:
    """``argv`` for a command that gets ``size`` bytes of input and then its end."""
    return [
        "/usr/bin/python3",
        "-I",
        "-S",
        "-c",
        LAUNCHER,
        str(size),
        str(WHOLE_INPUT_BYTES),
        *argv,
    ]


def rest_of_file(file: BinaryIO) -> memoryview:
    """The bytes of a real file from its position on, read as they are used."""
    start = file.tell()
    if os.fstat(file.fileno()).st_size <= start:
        return memoryview(b"")
    return memoryview(mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ))[start:]
