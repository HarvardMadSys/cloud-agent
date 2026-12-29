"""The sandbox manager's own copy of the deployment's profiling policy.

The sandbox manager holds no host credential, so it cannot ask the control plane: this
host's runner pushes the policy over the authenticated channel. ``start_stage_recording``
reads it for a *new* selection only. A header carrying a run's manifest is a continuation,
honoured whatever this policy says, so that the later stages of work selected before a
Stop still land.

Revisions only move forwards, so a delayed push cannot undo a Stop.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any

from cloud_agent_host.manager_api.routing import Refused
from cloud_agent_host.service.profiling_policy import _parse_policy_run
from cloud_agent_shared.contract.call import CONFLICT, INVALID
from cloud_agent_shared.contract.manager_host import AppliedProfilingPolicy, ProfilingPolicyPush
from cloud_agent_shared.operation_profiling import (
    MODE_ADMIN,
    ControlState,
    policy_store,
)
from cloud_agent_shared.profiling.schema import PROFILING_MODES

_POLICY_LOCK = threading.Lock()

#: What this sandbox manager has applied, read back by the runner that pushed it.
_APPLIED: dict[str, Any] = {"revision": 0, "run_id": None, "applied_at": None}


def applied_state() -> dict[str, Any]:
    """What this sandbox manager has applied, for the runner's own diagnostics."""
    return dict(_APPLIED)


def _in_force(*, changed: bool) -> AppliedProfilingPolicy:
    return AppliedProfilingPolicy.model_construct(**applied_state(), accepted=True, changed=changed)


def apply_received_policy(push: ProfilingPolicyPush) -> AppliedProfilingPolicy:
    """Apply one profiling policy this host's runner pushed; idempotent by revision."""
    revision, mode = push.revision, push.mode
    if revision < 0:
        raise Refused(INVALID, "revision must be a non-negative integer")
    if mode not in PROFILING_MODES:
        raise Refused(INVALID, "unknown profiling mode")
    with _POLICY_LOCK:
        current = _APPLIED["revision"]
        if revision < current:
            raise Refused(CONFLICT, f"policy revision {revision} is behind the applied {current}")
        if revision == current and _APPLIED["applied_at"] is not None:
            return _in_force(changed=False)
        run = None
        if mode == MODE_ADMIN and push.run is not None:
            run = _parse_policy_run(push.run)
            if run is None:
                raise Refused(INVALID, "the run descriptor is unusable")
        policy_store().publish(ControlState(mode=mode, config_version=revision, run=run))
        _APPLIED.update(
            revision=revision,
            run_id=run.run_id if run is not None else None,
            applied_at=datetime.now(UTC).isoformat(),
        )
    return _in_force(changed=True)
