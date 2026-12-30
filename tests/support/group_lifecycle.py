"""Set a test group's lifecycle by the flag names it had before ``GroupLifecycleState``.

Tests describe a group's state as the wire and the logs name it --
``starting``, ``stopping``, ``snapshotting`` -- and these helpers write the
equivalent state directly, the way a test arranges any other field. A
``stopping`` group is stopped by a shutdown retry, the one holder that needs no
lifecycle check, and an ``archive_request_id`` holds the stop for that request.

:func:`set_strict_checks` makes a violation fail the test that caused it; the
unit tests' ``conftest.py`` turns it on for the whole session.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from cloud_agent_host.supervisor.group_lifecycle_state import (
    START,
    ExclusiveHolder,
    GroupLifecycleState,
    Hold,
    RunLabel,
    StopHolder,
    _Checks,
)

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_state import _Group

#: The flag names :func:`set_flags` accepts.
FLAGS = frozenset(
    {
        "starting",
        "stopping",
        "snapshotting",
        "lifecycle_check",
        "start_failed",
        "container_lost",
        "archive_request_id",
        "unfinished_stop",
        "lifecycle_generation",
        "start_seq",
        "run_unfenced",
        "sealed_seq",
    }
)


def set_strict_checks(enabled: bool) -> None:
    """Raise on a violated precondition and check every transition, or only log.

    Production only logs a violation and carries on.
    """
    _Checks.strict = enabled


def new_state(**flags: Any) -> GroupLifecycleState:
    """A lifecycle under a fresh lock, set by :func:`apply_flags`."""
    life = GroupLifecycleState(threading.Condition(threading.RLock()))
    apply_flags(life, **flags)
    return life


def set_flags(group: _Group, **flags: Any) -> None:
    """Set ``group``'s lifecycle by the old flag names."""
    apply_flags(group.life, **flags)


def apply_flags(life: GroupLifecycleState, **flags: Any) -> None:
    """Write the state the old flags describe into ``life``; unnamed parts are kept."""
    unknown = set(flags) - FLAGS
    if unknown:
        raise TypeError(f"not lifecycle flags: {sorted(unknown)}")
    if "starting" in flags:
        life.start = Hold(START) if flags["starting"] else None
    if "archive_request_id" in flags:
        request = flags["archive_request_id"]
        life.stop = None if request is None else Hold(StopHolder.ARCHIVE_HOLD, request)
    if "stopping" in flags and (life.stop is None) == bool(flags["stopping"]):
        life.stop = Hold(StopHolder.SHUTDOWN_RETRY) if flags["stopping"] else None
    if "snapshotting" in flags:
        life.exclusive = Hold(ExclusiveHolder.ENVIRONMENT) if flags["snapshotting"] else None
    if "lifecycle_check" in flags:
        life.check = flags["lifecycle_check"]
    if "start_failed" in flags:
        life.last_start_failed = bool(flags["start_failed"])
    if "container_lost" in flags:
        life.container_lost = bool(flags["container_lost"])
    if "unfinished_stop" in flags:
        life.unfinished_stop = flags["unfinished_stop"]
    if "lifecycle_generation" in flags:
        life.generation = flags["lifecycle_generation"]
    run = life.run
    life.run = RunLabel(
        start_seq=flags.get("start_seq", run.start_seq),
        unfenced=flags.get("run_unfenced", run.unfenced),
        sealed_seq=flags.get("sealed_seq", run.sealed_seq),
    )
