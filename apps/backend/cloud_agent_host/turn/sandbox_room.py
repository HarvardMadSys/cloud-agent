"""What a sandbox has left of its limits of processes and disk, read inside it.

A program that meets a limit says so in words of its own, or ends without any. So a turn that could
not start asks the sandbox itself before it names one of them.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_WORKDIR,
    ChatSandboxStatus,
    SandboxNotRunning,
)
from cloud_agent_host.container.process_headroom import SANDBOX_PIDS_LIMIT, refused_a_process
from cloud_agent_host.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec

logger = get_logger("cloud_agent_host.runner")

#: As many threads and processes as the start of an agent's CLI has at the same time.
_START_THREADS = 32
#: Less free disk than this is none: what met the limit may have removed what it had written.
_MIN_FREE_DISK_BYTES = 64 * 1024 * 1024
_TIMEOUT_S = 10.0
#: How long Docker may take to notice that a sandbox's machine has ended.
_STOP_NOTICED_S, _STOP_POLL_S = 5.0, 0.5
#: The kernel counts a thread as a process. The threads this one starts end with it.
_PROGRAM = """
import json, os, sys, threading

done = threading.Event()
processes = True
try:
    for _ in range(int(sys.argv[2])):
        threading.Thread(target=done.wait, daemon=True).start()
except RuntimeError:
    processes = False
done.set()
disk = os.statvfs(sys.argv[1])
print(json.dumps({"processes": processes, "disk": disk.f_bavail * disk.f_frsize}))
"""


@dataclass(frozen=True)
class SandboxRoom:
    """Whether a sandbox can take the start of an agent's CLI, and whether its disk has space."""

    processes: bool = True
    disk: bool = True
    #: Its container has ended or never started, so nothing in it could answer.
    stopped: bool = False


def _is_full(processes: int) -> bool:
    return processes >= SANDBOX_PIDS_LIMIT - _START_THREADS


def sandbox_room(
    manager: ChatSandboxManager, spec: ChatSandboxSpec, *, container_id: str | None = None
) -> SandboxRoom:
    """Ask the sandbox what it has left. One that gives no answer is not said to be full.

    ``container_id`` is the container the turn began in, if it knows: another one has not stopped.
    """
    said = ""
    answered = False
    try:
        result = manager.exec_capture(
            spec,
            ["python3", "-I", "-c", _PROGRAM, CHAT_WORKDIR, str(_START_THREADS)],
            workdir="/",
            timeout_s=_TIMEOUT_S,
            headroom=False,
        )
        answered = True
        if refused_a_process(result):
            # The host's own limits make Docker say the same.
            return SandboxRoom(processes=not _is_full(manager.process_count(spec) or 0))
        said = (result.stdout + result.stderr).decode(errors="replace")[-300:]
        answer = json.loads(result.stdout)
        processes = answer["processes"] is not False
        if not processes:
            processes = not _is_full(manager.process_count(spec) or SANDBOX_PIDS_LIMIT)
        return SandboxRoom(
            processes=processes,
            disk=int(answer["disk"]) >= _MIN_FREE_DISK_BYTES,
        )
    except Exception as exc:
        logger.warning("sandbox gave no answer about its limits: %s %r", type(exc).__name__, said)
        if answered:
            return SandboxRoom()
        wait_s = 0.0 if isinstance(exc, SandboxNotRunning) else _STOP_NOTICED_S
        return SandboxRoom(stopped=_has_stopped(manager, spec, container_id, wait_s))


def _has_stopped(
    manager: ChatSandboxManager, spec: ChatSandboxSpec, container_id: str | None, wait_s: float
) -> bool:
    """Whether Docker says the sandbox does not run. One it cannot say that of has not stopped.

    Nor has one that is dead: Docker cannot start such a container again.
    """
    until = time.monotonic() + wait_s
    while True:
        try:
            found = manager.inspect(spec.container_name)
        except Exception as exc:
            logger.warning("sandbox could not be inspected: %s", type(exc).__name__)
            return False
        if found is None or (container_id is not None and found.container_id != container_id):
            return False
        if found.status is not ChatSandboxStatus.RUNNING:
            return found.status in (ChatSandboxStatus.CREATED, ChatSandboxStatus.STOPPED)
        if time.monotonic() >= until:
            return False
        time.sleep(_STOP_POLL_S)
