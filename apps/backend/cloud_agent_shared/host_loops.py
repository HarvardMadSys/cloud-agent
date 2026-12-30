"""The loops of a host's processes, by the names that logs and metrics use, and their report.

A host reports for each loop the whole seconds since its last success, or ``None`` when it had none
since the process started. An age means the same on two machines whose clocks disagree.
"""

from __future__ import annotations

from typing import Final, Literal, get_args

from cloud_agent_shared.storable_fields import INTEGER_MAX

RunnerLoop = Literal["claims"]
SandboxManagerLoop = Literal[
    "network_guard",
    "lost_turns",
    "idle_sweep",
    "member_samples",
    "run_recorder",
    "checkpoint_retry",
    "terminal_reaper",
    "sign_in_reaper",
]
HostLoop = Literal[RunnerLoop, SandboxManagerLoop]

RUNNER_LOOPS: Final[tuple[RunnerLoop, ...]] = get_args(RunnerLoop)
SANDBOX_MANAGER_LOOPS: Final[tuple[SandboxManagerLoop, ...]] = get_args(SandboxManagerLoop)
HOST_LOOPS: Final[tuple[HostLoop, ...]] = get_args(HostLoop)

#: The oldest success a report can tell of.
MAX_LOOP_AGE_S: Final = INTEGER_MAX

HostLoopReport = dict[HostLoop, int | None]


def read_loop_report(value: object) -> HostLoopReport:
    """What a report from another process says of the loops known here; the rest is dropped."""
    if not isinstance(value, dict):
        return {}
    return {name: value[name] for name in HOST_LOOPS if name in value and _is_loop_age(value[name])}


def _is_loop_age(value: object) -> bool:
    if value is None:
        return True
    # A boolean is an ``int`` to Python.
    return type(value) is int and 0 <= value <= MAX_LOOP_AGE_S
