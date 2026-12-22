"""The host's bounded, read-only count of its retained chat containers.

One ``docker container ls`` with a JSON Go template and no inspection. A capped or timed-out run is
reported unavailable rather than as the smaller count it managed to read.
"""

from __future__ import annotations

import contextlib
import json
import os
import selectors
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_NAMESPACE_LABEL,
    CHAT_SANDBOX_ID_LABEL,
    CHAT_SANDBOX_LABEL,
)
from cloud_agent_shared.host_capacity import OTHER_STATES

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from _typeshed import FileDescriptorLike


#: Docker states counted on their own.
RUNNING_STATE = "running"
STOPPED_STATE = "exited"

INVENTORY_AVAILABLE = "available"
INVENTORY_PARTIAL = "partial"
INVENTORY_UNAVAILABLE = "unavailable"

#: Bounded identifiers: they are stored, compared and counted.
REASON_NAMESPACE_UNSET = "namespace_unset"
REASON_DOCKER_UNAVAILABLE = "docker_unavailable"
REASON_DOCKER_TIMEOUT = "docker_timeout"
REASON_DOCKER_OUTPUT_LIMIT = "docker_output_limit"
REASON_DOCKER_LINE_LIMIT = "docker_line_limit"
REASON_DOCKER_MALFORMED_OUTPUT = "docker_malformed_output"
REASON_UNKNOWN_STATE = "unknown_state"


class CommandStatus(StrEnum):
    """How a bounded child process ended."""

    OK = "ok"
    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"
    OUTPUT_LIMIT = "output_limit"
    LINE_LIMIT = "line_limit"


@dataclass(frozen=True)
class CommandResult:
    """The outcome of one bounded child process; output only when ``status`` is ``OK``."""

    status: CommandStatus
    stdout: str = ""
    stderr: str = ""


def run_bounded_command(
    argv: Sequence[str],
    *,
    timeout_s: float,
    max_stdout_bytes: int,
    max_stderr_bytes: int,
    max_lines: int,
) -> CommandResult:
    """Run one child process, with its output capped while it is read, not after.

    Over-budget and timed-out runs have had their process group killed and reaped before this
    returns.
    """
    if shutil.which(argv[0]) is None:
        return CommandResult(status=CommandStatus.UNAVAILABLE)
    try:
        child = subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError:
        return CommandResult(status=CommandStatus.UNAVAILABLE)
    return _drain_child(
        child,
        timeout_s=timeout_s,
        max_stdout_bytes=max_stdout_bytes,
        max_stderr_bytes=max_stderr_bytes,
        max_lines=max_lines,
    )


@dataclass
class _BoundedOutput:
    max_stdout_bytes: int
    max_stderr_bytes: int
    max_lines: int
    stdout: bytearray = field(default_factory=bytearray)
    stderr: bytearray = field(default_factory=bytearray)
    lines: int = 0

    def add(self, sink: bytearray, chunk: bytes) -> CommandStatus | None:
        limit = self.max_stdout_bytes if sink is self.stdout else self.max_stderr_bytes
        if len(sink) + len(chunk) > limit:
            return CommandStatus.OUTPUT_LIMIT if sink is self.stdout else CommandStatus.UNAVAILABLE
        sink.extend(chunk)
        if sink is self.stdout:
            self.lines += chunk.count(b"\n")
            if self.lines > self.max_lines:
                return CommandStatus.LINE_LIMIT
        return None


def _drain_child(
    child: subprocess.Popen[bytes],
    *,
    timeout_s: float,
    max_stdout_bytes: int,
    max_stderr_bytes: int,
    max_lines: int,
) -> CommandResult:
    deadline = time.monotonic() + timeout_s
    output = _BoundedOutput(
        max_stdout_bytes=max_stdout_bytes,
        max_stderr_bytes=max_stderr_bytes,
        max_lines=max_lines,
    )
    try:
        status = _read_pipes(child, output, deadline=deadline)
        if status is None:
            status = _wait_for_exit(child, deadline=deadline)
    except BaseException:
        # Nothing else holds the child, so it would outlive its deadline.
        _kill_child(child)
        raise
    if status is not CommandStatus.OK or child.poll() is None:
        _kill_child(child)
    stderr = bytes(output.stderr[:max_stderr_bytes]).decode("utf-8", "replace").strip()
    if status is not CommandStatus.OK:
        return CommandResult(status=status, stderr=stderr)
    return CommandResult(
        status=CommandStatus.OK,
        stdout=bytes(output.stdout).decode("utf-8", "replace"),
        stderr=stderr,
    )


def _read_pipes(
    child: subprocess.Popen[bytes], output: _BoundedOutput, *, deadline: float
) -> CommandStatus | None:
    """Read both pipes into ``output``; ``None`` means both reached EOF in time."""
    selector = selectors.DefaultSelector()
    streams: dict[FileDescriptorLike | None, bytearray] = {
        child.stdout: output.stdout,
        child.stderr: output.stderr,
    }
    try:
        for stream in streams:
            if stream is not None:
                selector.register(stream, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return CommandStatus.TIMEOUT
            for key, _ in selector.select(timeout=remaining):
                try:
                    chunk = os.read(key.fd, 65536)
                except OSError:
                    chunk = b""
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                exceeded = output.add(streams[key.fileobj], chunk)
                if exceeded is not None:
                    return exceeded
    finally:
        selector.close()
    return None


def _wait_for_exit(child: subprocess.Popen[bytes], *, deadline: float) -> CommandStatus:
    try:
        code = child.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return CommandStatus.TIMEOUT
    return CommandStatus.OK if code == 0 else CommandStatus.UNAVAILABLE


def _kill_child(child: subprocess.Popen[bytes]) -> None:
    """Kill a child and everything it started, then reap it."""
    try:
        os.killpg(os.getpgid(child.pid), 9)
    except OSError:
        # The group is gone, or the pid was reaped between the two calls.
        with contextlib.suppress(OSError):
            child.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        child.wait(timeout=5.0)
    for stream in (child.stdout, child.stderr):
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()


@dataclass(frozen=True)
class SandboxInventory:
    """Counts of one deployment namespace's retained containers on one Docker host.

    Containers, not memberships: a Fork adds a member to a group that already has one.
    """

    namespace: str | None
    status: str
    running: int | None
    stopped: int | None
    other_states: dict[str, int | None] = field(default_factory=dict)
    reason: str | None = None
    duplicate_sandbox_id: bool = False

    def as_payload(self) -> dict[str, Any]:
        """Return the fixed wire shape of this inventory."""
        return {
            "namespace": self.namespace,
            "status": self.status,
            "running": self.running,
            "stopped": self.stopped,
            "other_states": {name: self.other_states.get(name) for name in OTHER_STATES},
            "reason": self.reason,
            "duplicate_sandbox_id": self.duplicate_sandbox_id,
        }


def unavailable_inventory(*, namespace: str | None, reason: str) -> SandboxInventory:
    """An inventory that could not be established: its counts are ``None``, never zero."""
    return SandboxInventory(
        namespace=namespace,
        status=INVENTORY_UNAVAILABLE,
        running=None,
        stopped=None,
        other_states=dict.fromkeys(OTHER_STATES),
        reason=reason,
    )


def docker_list_argv(*, docker_binary: str) -> list[str]:
    """The read-only listing command; no per-container inspect, whose cost disturbs lifecycles."""
    template = (
        '{"id":{{json .ID}}'
        f',"namespace":{{{{json (.Label "{CHAT_NAMESPACE_LABEL}")}}}}'
        f',"sandbox_id":{{{{json (.Label "{CHAT_SANDBOX_ID_LABEL}")}}}}'
        ',"state":{{json .State}}}'
    )
    return [
        docker_binary,
        "container",
        "ls",
        "--all",
        "--no-trunc",
        "--filter",
        f"label={CHAT_SANDBOX_LABEL}=true",
        "--format",
        template,
    ]


def parse_docker_rows(stdout: str) -> list[dict[str, Any]]:
    """Parse the listing's JSON lines; any malformed line raises ``ValueError``."""
    rows: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError("listing line is not an object")
        if not isinstance(row.get("id"), str) or not row["id"]:
            raise ValueError("listing line has no container id")
        if row.get("namespace") is not None and not isinstance(row["namespace"], str):
            raise ValueError("listing line has a non-string namespace")
        rows.append(row)
    return rows


def build_inventory(rows: Sequence[Mapping[str, Any]], *, namespace: str) -> SandboxInventory:
    """Count the retained containers whose namespace label is exactly ``namespace``."""
    counts: dict[str, int] = dict.fromkeys((RUNNING_STATE, STOPPED_STATE, *OTHER_STATES), 0)
    unknown = False
    seen_sandbox_ids: set[str] = set()
    duplicate = False
    for row in rows:
        if row.get("namespace") != namespace:
            continue
        sandbox_id = row.get("sandbox_id")
        if isinstance(sandbox_id, str) and sandbox_id:
            if sandbox_id in seen_sandbox_ids:
                duplicate = True
            seen_sandbox_ids.add(sandbox_id)
        state = row.get("state")
        if isinstance(state, str) and state in counts:
            counts[state] += 1
        else:
            unknown = True
    return SandboxInventory(
        namespace=namespace,
        status=INVENTORY_PARTIAL if unknown else INVENTORY_AVAILABLE,
        running=counts[RUNNING_STATE],
        stopped=counts[STOPPED_STATE],
        other_states={name: counts[name] for name in OTHER_STATES},
        reason=REASON_UNKNOWN_STATE if unknown else None,
        duplicate_sandbox_id=duplicate,
    )
