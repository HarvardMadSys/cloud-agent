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

from fastapi import HTTPException

from cloud_agent_host.service.profiling_policy import _parse_policy_run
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


def apply_received_policy(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply one profiling policy this host's runner pushed; idempotent by revision."""
    revision, mode, descriptor = payload.get("revision"), payload.get("mode"), payload.get("run")
    if not isinstance(revision, int) or revision < 0:
        raise HTTPException(status_code=422, detail="revision must be a non-negative integer")
    if mode not in PROFILING_MODES:
        raise HTTPException(status_code=422, detail="unknown profiling mode")
    with _POLICY_LOCK:
        current = _APPLIED["revision"]
        if revision < current:
            raise HTTPException(
                status_code=409,
                detail=f"policy revision {revision} is behind the applied {current}",
            )
        if revision == current and _APPLIED["applied_at"] is not None:
            return {**applied_state(), "accepted": True, "changed": False}
        run = None
        if mode == MODE_ADMIN and descriptor is not None:
            run = _parse_policy_run(descriptor) if isinstance(descriptor, dict) else None
            if run is None:
                raise HTTPException(status_code=422, detail="the run descriptor is unusable")
        policy_store().publish(
            ControlState(
                mode=mode,
                config_version=revision,
                run=run,
                stop_reason="stopped" if mode == MODE_ADMIN and run is None else "",
            )
        )
        _APPLIED.update(
            revision=revision,
            run_id=run.run_id if run is not None else None,
            applied_at=datetime.now(UTC).isoformat(),
        )
    return {**applied_state(), "accepted": True, "changed": True}
