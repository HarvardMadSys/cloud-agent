"""File operations that hold against a workspace whose owner is hostile."""

from __future__ import annotations

import ctypes
import errno
import os

#: The program's own umask: a folder it makes is writable for the agents' group, as theirs are.
UMASK = 0o002

_OPENAT2 = 437  # The same number on every architecture.
_RESOLVE_NO_SYMLINKS = 0x04
_RESOLVE_BENEATH = 0x08
#: A rename elsewhere in the tree can fail a lookup that was fine; the kernel asks to try again.
_ATTEMPTS = 8

#: Why a path cannot be opened that was there before: it is gone, or something else took its place.
MOVED = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EXDEV)

_libc = ctypes.CDLL(None, use_errno=True)


class HistoryError(Exception):
    """A failure the host acts on by its ``code``.

    ``path`` names what in the workspace caused it, and ``before`` the point of the state that a
    restore given up half way began with. ``closed`` has the folders that only their owners can
    open for a restore, under each owner's uid.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        path: str | None = None,
        before: str | None = None,
        closed: dict[int, list[str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.path = path
        self.before = before
        self.closed = closed or {}


class _OpenHow(ctypes.Structure):
    _fields_ = (
        ("flags", ctypes.c_uint64),
        ("mode", ctypes.c_uint64),
        ("resolve", ctypes.c_uint64),
    )


def open_beneath(root: int, path: str, flags: int) -> int:
    """Open ``path`` below the directory ``root``, refusing a link in any part of it.

    A FIFO cannot hang it: the caller checks what it opened.
    """
    flags |= os.O_CLOEXEC
    if not flags & os.O_PATH:
        flags |= os.O_NONBLOCK  # openat2 refuses it for a path that is not opened.
    how = _OpenHow(flags, 0, _RESOLVE_BENEATH | _RESOLVE_NO_SYMLINKS)
    name = os.fsencode(path or ".")
    for _ in range(_ATTEMPTS):
        opened = _libc.syscall(
            ctypes.c_long(_OPENAT2),
            ctypes.c_int(root),
            ctypes.c_char_p(name),
            ctypes.byref(how),
            ctypes.c_size_t(ctypes.sizeof(how)),
        )
        if opened >= 0:
            return int(opened)
        code = ctypes.get_errno()
        if code not in (errno.EAGAIN, errno.EINTR):
            break
    if code == errno.ENOSYS:
        raise HistoryError("unsupported", "this kernel has no openat2")
    raise OSError(code, os.strerror(code), path)


def flush(directory: int) -> None:
    """Write out the filesystem ``directory`` is on.

    A write through a shared memory map moves a file's times only the first time after its page was
    written out, so without this a second one leaves no trace.
    """
    if _libc.syncfs(ctypes.c_int(directory)):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def split(path: str) -> tuple[str, str]:
    """The folder of ``path`` ("" for the workspace itself) and its name there."""
    folder, _, name = path.rpartition("/")
    return folder, name


def printable(path: str) -> str:
    """``path`` for a JSON answer: a name that is not UTF-8 cannot be sent as it is."""
    return os.fsencode(path).decode("utf-8", "replace")
