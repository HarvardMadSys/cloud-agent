"""How much memory the sandboxes of this server may still take.

Two things run out. The server's memory is one. The other exists only under Kata: its QEMU
backs a guest's memory with a file in the server's ``/dev/shm``, so that virtio-fs can share it.
That is a tmpfs with a size of its own, half the memory unless it was mounted otherwise. A guest
that touches a page beyond it dies at once, however much memory the server has left.

Both are read from read-only binds the host Compose file makes, because a container's own
``/dev/shm`` is another file system. What cannot be read is not reported, so it is never
pressure.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from cloud_agent_host import host_capacity

_MIB = 1024 * 1024
_GIB = 1024 * _MIB

#: Below this much a server takes no new sandbox, and a start first stops idle ones. This is for
#: what a sandbox touches as it starts and works. Its configured limit is far more, and neither
#: Kata nor Docker sets that aside: counted in full, it would leave most of a server unused.
NEW_SANDBOX_BYTES = 2 * _GIB
#: Below this much the sandbox manager begins to stop idle sandboxes, before anybody waits for
#: the memory. Also what ends the shortage at :data:`NEW_SANDBOX_BYTES`.
RECLAIM_BYTES = 3 * _GIB
#: What it stops idle sandboxes for once it has begun.
RECLAIMED_BYTES = 4 * _GIB
#: From this size on the amounts above hold in full. A smaller pool keeps the same share free.
_FULL_MARKS_BYTES = 8 * _GIB

#: An empty directory of the server's ``/dev/shm``, beside the proc files (``host_capacity.DEFAULT_PROC_ROOT``).
SHM_DIR = "shm"


@dataclass(frozen=True)
class MemoryRoom:
    """What is left of one pool of memory that sandboxes take from."""

    name: str
    available: int
    total: int

    def below(self, mark: int) -> bool:
        """Whether less than ``mark`` is left, or its share of a small pool."""
        return self.available < self.kept(mark)

    def kept(self, mark: int) -> int:
        """``mark`` as it applies to a pool of this size."""
        return min(mark, self.total * mark // _FULL_MARKS_BYTES)

    @property
    def available_mib(self) -> int:
        """What is left, in MiB."""
        return self.available // _MIB


class MemoryProbe:
    """Reads the pools the sandboxes of one container runtime take their memory from."""

    def __init__(self, *, kata: bool, root: str | None = None) -> None:
        self._kata = kata
        self._root = root

    def short(
        self, mark: int, *, before: MemoryRoom | None = None, until: int = 0
    ) -> MemoryRoom | None:
        """A pool with less than ``mark`` left, or ``None``.

        The pool that was short ``before`` counts as short ``until`` it has that much.
        """
        for room in self.rooms():
            again = before is not None and before.name == room.name
            if room.below(until if again else mark):
                return room
        return None

    def rooms(self) -> list[MemoryRoom]:
        """Every pool that can be read now."""
        root = Path(self._root or host_capacity.DEFAULT_PROC_ROOT)
        rooms = [self._memory(root), self._shm(root / SHM_DIR) if self._kata else None]
        return [room for room in rooms if room is not None]

    @staticmethod
    def _memory(root: Path) -> MemoryRoom | None:
        text = host_capacity.read_text_file(root, host_capacity.PROC_MEMINFO_FILE)
        total, available = (None, None) if text is None else host_capacity.parse_meminfo(text)
        if not total or available is None:
            return None
        return MemoryRoom("memory", available, total)

    @staticmethod
    def _shm(path: Path) -> MemoryRoom | None:
        try:
            # Any user of the server may write to its /dev/shm, and so may have made this name
            # before Docker did. What is there then says nothing about the pool.
            if os.stat(path).st_uid != 0:
                return None
            read = os.statvfs(path)
        except OSError:
            return None
        # A tmpfs mounted without a limit reports no blocks at all.
        if not read.f_blocks:
            return None
        return MemoryRoom(
            "memory for sandboxes in /dev/shm",
            read.f_bavail * read.f_frsize,
            read.f_blocks * read.f_frsize,
        )


def no_new_sandbox(probe: MemoryProbe, before: MemoryRoom | None) -> MemoryRoom | None:
    """The pool without room for a new sandbox now, or ``None``.

    ``before`` is the last answer: a shortage ends only with clearly more than began it.
    """
    return probe.short(NEW_SANDBOX_BYTES, before=before, until=RECLAIM_BYTES)


def new_sandbox_memory_error(room: MemoryRoom) -> str:
    """Why a server on which ``room`` is short takes no new sandbox."""
    return (
        f"new sandbox declined: the server has {room.available_mib} MiB of {room.name} left and "
        f"keeps {room.kept(NEW_SANDBOX_BYTES) // _MIB} MiB free. It takes new sandboxes again "
        f"from {room.kept(RECLAIM_BYTES) // _MIB} MiB on. Chats whose sandbox is here go on."
    )
