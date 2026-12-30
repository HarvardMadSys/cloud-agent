"""Bounded commands an owner's request runs inside its workspace."""

from __future__ import annotations

import queue
import time
from typing import TYPE_CHECKING

from cloud_agent_host.bounded_output import utf8_tail
from cloud_agent_host.container.process_output import pump_process
from cloud_agent_host.container.sandbox import SandboxError, SandboxSpec
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.refused_call import Refused
from cloud_agent_shared.contract.manager_workspaces import TIMED_OUT, TOO_LARGE
from cloud_agent_shared.host_settings import SANDBOX_MANAGER_SETTING_KEYS, default_values

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from cloud_agent_host.container.sandbox import SandboxBackend, SandboxProcess

logger = get_logger("cloud_agent_host.sandbox_manager")

_DEFAULT_SETTINGS = default_values(SANDBOX_MANAGER_SETTING_KEYS)
MAX_COMMAND_OUTPUT_BYTES = _DEFAULT_SETTINGS["workspace_command_output_max_mib"] * 1024 * 1024
#: The most of a failed command's stderr one log record holds.
_LOGGED_STDERR_CHARS = 2000
DEFAULT_COMMAND_TIMEOUT_S = float(_DEFAULT_SETTINGS["workspace_command_timeout_s"])


def log_command_failure(exit_code: int, stderr: str) -> None:
    """Record a failed command's stderr, which may be Docker's, so no owner is answered with it."""
    logger.warning(
        "workspace request failed: exit %d: %r",
        exit_code,
        stderr.strip()[-_LOGGED_STDERR_CHARS:],
        extra={"event": "workspace_request_failed", "exit_code": exit_code},
    )


def _stop_overrun_command(process: SandboxProcess) -> None:
    """Stop a bounded command that overran, keeping why it was stopped.

    A command can finish just before its kill, leaving no receipt to honour, so a failed kill
    is logged rather than raised in place of the caller's answer.
    """
    try:
        process.kill()
    except (SandboxError, OSError):
        logger.warning("workspace_command_kill_failed", exc_info=True)


def _run_sandbox(
    backend: SandboxBackend,
    *,
    workdir: Path | str,
    script: str,
    env: dict[str, str],
    timeout_s: float,
    max_output_bytes: int = MAX_COMMAND_OUTPUT_BYTES,
) -> tuple[int, str, str]:
    """Run a bounded command and return status, stdout and stderr."""
    process = backend.spawn(
        SandboxSpec(
            argv=["/bin/sh", "-lc", script],
            workdir=str(workdir),
            env={**backend.base_env(), "GIT_CONFIG_NOSYSTEM": "1", **env},
        )
    )

    def output_then_status() -> Iterator[str | int]:
        yield from process.chunks()
        # Queued behind the output, so the deadline also covers a command that keeps running
        # after it closed its stdout.
        yield process.wait()

    output = pump_process(process, output_then_status(), name="workspace-command")
    deadline = time.monotonic() + timeout_s
    chunks: list[str] = []
    size = 0
    exit_code: int | None = None
    try:
        while exit_code is None:
            if time.monotonic() > deadline:
                output.close(drain=True)
                _stop_overrun_command(process)
                process.wait()
                raise Refused(TIMED_OUT, "workspace command timed out")
            try:
                chunk = output.get(timeout=0.2)
            except queue.Empty:
                continue
            if isinstance(chunk, int):
                exit_code = chunk
            elif chunk is not None:
                size += len(chunk.encode("utf-8", errors="replace"))
                if size > max_output_bytes:
                    output.close(drain=True)
                    _stop_overrun_command(process)
                    process.wait()
                    raise Refused(TOO_LARGE, "workspace command output is too large")
                chunks.append(chunk)
        stderr = utf8_tail(process.stderr_text(), max_output_bytes)
    except Refused:
        raise  # an overrun, whose command was stopped above
    except BaseException:
        if exit_code is None:
            output.close(drain=True)
            process.abandon()
        raise
    finally:
        output.close()
    return exit_code, "".join(chunks), stderr
