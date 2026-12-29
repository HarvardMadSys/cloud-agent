"""Stand-ins for the calls that wait until written data is on the disk.

They matter to a machine that loses power, which no unit test does, and cost what the disk is busy
with: ``test_workspace_history.py`` alone made 17,000 of them, half an hour on a CI machine whose
disk many jobs share. No time limit ends a process while it waits there.
"""

from __future__ import annotations

import os
import sqlite3
from typing import TYPE_CHECKING, Any

from cloud_agent_host.workspace_history import guest_files

if TYPE_CHECKING:
    from collections.abc import Callable

#: The calls that do wait, for the tests of what else they do.
real_fsync = os.fsync
real_syncfs = guest_files._libc.syncfs
_connect = sqlite3.connect


class _Database(sqlite3.Connection):
    def execute(self, sql: str, *parameters: Any) -> sqlite3.Cursor:
        if sql == "pragma synchronous=full":
            sql = "pragma synchronous=off"
        return super().execute(sql, *parameters)


def skip_disk_waits(replace: Callable[[Any, str, Any], None] = setattr) -> None:
    """Let this process write without waiting for the disk. Programs that it starts still wait."""

    def fsync(descriptor: Any) -> None:
        os.fstat(descriptor if isinstance(descriptor, int) else descriptor.fileno())

    def connect(*args: Any, **options: Any) -> sqlite3.Connection:
        database = _connect(*args, **{"factory": _Database, **options})
        database.execute("pragma synchronous=off")
        return database

    replace(os, "fsync", fsync)
    replace(sqlite3, "connect", connect)
    replace(guest_files._libc, "syncfs", lambda _descriptor: 0)
