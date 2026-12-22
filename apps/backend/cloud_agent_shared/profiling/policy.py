"""Cached control policy and per-run admission budgets for one producer process."""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass, replace
from typing import Any

from .models import ControlState, ProfilingRun
from .runs import parse_run
from .schema import (
    ENV_PROFILING_MODE,
    ENV_PROFILING_RUN,
    MODE_ADMIN,
    MODE_DISABLED,
    MODE_ENVIRONMENT,
    PRODUCER_INSTANCE_ID,
    PROFILING_MODES,
    STOP_REASON_UNAVAILABLE,
)

logger = logging.getLogger("cloud_agent_shared.operation_profiling")


class RuntimePolicyStore:
    """Thread-safe holder of the published collection config; a version never goes backwards."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: ControlState | None = None

    def publish(self, state: ControlState) -> ControlState:
        """Apply ``state`` unless an applied one is newer, and return the one in force."""
        with self._lock:
            if self._state is None or state.config_version >= self._state.config_version:
                self._state = state
            return self._state

    def suspend(self) -> None:
        """Withdraw the run at its applied version, when the control source cannot be read.

        Publishing a "no run" of a lower version would be refused as a rollback.
        """
        with self._lock:
            self._state = replace(
                self._state or ControlState(mode=MODE_ADMIN),
                run=None,
                stop_reason=STOP_REASON_UNAVAILABLE,
            )

    def clear(self) -> None:
        """Forget the configuration entirely."""
        with self._lock:
            self._state = None

    def published(self) -> ControlState | None:
        """Return the state in force, or ``None`` when none was published."""
        with self._lock:
            return self._state


_STORE = RuntimePolicyStore()


def policy_store() -> RuntimePolicyStore:
    """The process's policy store: its control source publishes, the collector reads."""
    return _STORE


# Process-wide state, down to ``_BUDGETS``. Tests reset it by name in
# ``tests/support/process_state.forget_profiling``: a global added here needs a
# line there too.

#: What a process outside Admin control collects for; changing it takes a restart.
_STATIC: ControlState | None = None

_MODE_LOCK = threading.Lock()
_MODE: str | None = None
_INVALID_MODE = ""
#: A refused mode is warned about once, because every request asks for the mode.
_INVALID_MODE_REPORTED = False

_BUDGET_LOCK = threading.Lock()


@dataclass
class _RunBudget:
    """One experiment's per-process root-operation allowance."""

    max_operations: int
    used: int = 0


_BUDGETS: dict[str, _RunBudget] = {}


def profile_mode() -> str:
    """The control source this deployment allows; an unrecognized value is ``disabled``."""
    global _MODE, _INVALID_MODE_REPORTED
    with _MODE_LOCK:
        if _MODE is None:
            _MODE = _read_mode()
        mode = _MODE
        invalid = "" if _INVALID_MODE_REPORTED else _INVALID_MODE
        if invalid:
            _INVALID_MODE_REPORTED = True
    if invalid:
        # Outside the lock: a log handler that asked about profiling would deadlock.
        logger.warning(
            "%s=%r is not a profiling mode (%s); profiling stays off",
            ENV_PROFILING_MODE,
            invalid,
            ", ".join(PROFILING_MODES),
        )
    return mode


def _read_mode() -> str:
    """Parse the mode; the caller reports a refusal, since a log under the lock could deadlock."""
    raw = (os.environ.get(ENV_PROFILING_MODE) or "").strip().lower()
    if not raw:
        return MODE_ADMIN
    global _INVALID_MODE
    if raw not in PROFILING_MODES:
        _INVALID_MODE = raw
        return MODE_DISABLED
    return raw


def _environment_run() -> ProfilingRun | None:
    """The run the static deployment descriptor names, if any."""
    # Compose passes the variable to every producer, blank when unset.
    raw = (os.environ.get(ENV_PROFILING_RUN) or "").strip()
    if not raw:
        return None
    try:
        return parse_run(raw)
    except ValueError as exc:
        logger.warning(
            "operation profiling is in environment mode but its run descriptor is "
            "unusable (%s); continuing without profiling",
            exc,
        )
        return None


def _load() -> ControlState:
    """The configuration this process acts on, from its one control source."""
    global _STATIC
    mode = profile_mode()
    if mode == MODE_ADMIN:
        return _STORE.published() or ControlState(mode=MODE_ADMIN)
    # Parsed outside a lock, because a log handler that asked about profiling
    # while the warning is written would deadlock.
    if _STATIC is None:
        _STATIC = ControlState(run=_environment_run() if mode == MODE_ENVIRONMENT else None)
    return _STATIC


def active_run() -> ProfilingRun | None:
    """Return the live run descriptor, or ``None`` when profiling is off."""
    return _load().run


def _claim_budget(run: ProfilingRun) -> bool:
    """Reserve one root-operation slot for this run, or refuse when used up."""
    if run.continuous:
        return True
    with _BUDGET_LOCK:
        budget = _BUDGETS.get(run.run_id)
        if budget is None:
            budget = _RunBudget(max_operations=run.max_operations)
            _BUDGETS[run.run_id] = budget
        if budget.max_operations <= budget.used:
            return False
        budget.used += 1
        return True


def _release_budget(run_id: str) -> None:
    """Return a reserved slot for a measurement that produced no record."""
    with _BUDGET_LOCK:
        budget = _BUDGETS.get(run_id)
        if budget is not None and budget.used > 0:
            budget.used -= 1


def budget_state(run_id: str) -> dict[str, Any]:
    """This process's allowance and usage for one run, for the Admin surface."""
    with _BUDGET_LOCK:
        budget = _BUDGETS.get(run_id)
        if budget is None:
            return {
                "scope": "producer_instance",
                "instance": PRODUCER_INSTANCE_ID,
                "max_operations": None,
                "used": 0,
                "exhausted": False,
            }
        return {
            "scope": "producer_instance",
            "instance": PRODUCER_INSTANCE_ID,
            "max_operations": budget.max_operations,
            "used": budget.used,
            "exhausted": budget.used >= budget.max_operations,
        }
