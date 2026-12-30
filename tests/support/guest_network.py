"""Run the guest-root script that writes a Kata guest's network files, on a test's own files."""

from __future__ import annotations

import fcntl
import os
import subprocess
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from cloud_agent_host.container.chat_sandbox_models import GUEST_OBSERVER_ROOT

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path


def run_guest_network_script(
    argv: list[str],
    files: Mapping[str, Path],
    *,
    lock_directory: Path,
    uid: Callable[[Path], int] = lambda _file: 0,
) -> subprocess.CompletedProcess[str]:
    """Run the real script of ``argv`` here, with ``files`` as what it finds at each guest path.

    ``lock_directory`` stands for the guest's root-only directory, and ``uid`` is each file's owner
    as the guest sees it. A lock that would block fails the script, since nothing here lets it go.
    """
    real_open, real_fstat, real_flock = os.open, os.fstat, fcntl.flock
    paths = {**files, GUEST_OBSERVER_ROOT: lock_directory}
    directories: list[int] = []

    def guest_open(path: str, flags: int) -> int:
        descriptor = real_open(paths.get(path, path), flags)
        if flags & os.O_DIRECTORY:
            directories.append(descriptor)
        return descriptor

    def guest_fstat(descriptor: int) -> SimpleNamespace:
        seen = real_fstat(descriptor)
        owner = next(
            (
                uid(file)
                for file in files.values()
                if file.exists() and os.stat(file).st_ino == seen.st_ino
            ),
            seen.st_uid,
        )
        return SimpleNamespace(st_uid=owner, st_mode=seen.st_mode)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(os, "open", guest_open)
        patch.setattr(os, "fstat", guest_fstat)
        patch.setattr(fcntl, "flock", lambda fd, how: real_flock(fd, how | fcntl.LOCK_NB))
        patch.setattr(sys, "argv", ["-c", *argv[4:]])
        try:
            exec(compile(argv[3], "<guest-network>", "exec"), {})
        except (RuntimeError, OSError, ValueError) as exc:
            return subprocess.CompletedProcess(argv, 1, "", str(exc))
        finally:
            # In the guest, the end of the script's process closes it and so drops the lock.
            for descriptor in directories:
                os.close(descriptor)
    return subprocess.CompletedProcess(argv, 0, "", "")
