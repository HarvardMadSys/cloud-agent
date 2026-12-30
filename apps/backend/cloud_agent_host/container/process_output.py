"""Reading what a sandbox's process writes, without leaving the process behind."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from cloud_agent_host.bounded_output import OutputPump

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_host.container.sandbox import SandboxProcess
    from cloud_agent_shared.log_context import LogIds

_T = TypeVar("_T")


def pump_process(
    process: SandboxProcess, values: Iterator[_T], *, name: str, log_ids: LogIds | None = None
) -> OutputPump[_T]:
    """Read ``process`` through an :class:`OutputPump`, stopping it if none can start."""
    try:
        return OutputPump(values, name=name, log_ids=log_ids)
    except BaseException:
        process.abandon()
        raise
