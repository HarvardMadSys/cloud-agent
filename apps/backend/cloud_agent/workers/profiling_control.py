"""Publishes the control row to this process's profiling policy store.

Only the main control-plane process runs it: it alone roots file and terminal
requests, and they consult the published snapshot, never the database.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.logging_utils import get_logger
from cloud_agent_shared.operation_profiling import (
    MODE_ADMIN,
    SOURCE_ADMIN,
    ControlState,
    ProfilingRun,
    parse_run as parse_profile_run,
    policy_store,
    profile_mode,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.application.profiling_control import ProfilingControlService

logger = get_logger(__name__)

#: While a run is in force, so that a Stop lands soon.
ACTIVE_INTERVAL_S = 5.0
IDLE_INTERVAL_S = 30.0
ERROR_INTERVAL_S = 10.0


class ProfilingPolicyWorker:
    """One control-plane process's view of the deployment's control state."""

    def __init__(self, *, service: ProfilingControlService) -> None:
        """Bind the loop to the deployment whose control state it publishes."""
        self._service = service
        self._wake = asyncio.Event()

    def wake(self) -> None:
        """Ask the loop to refresh now rather than at the next interval."""
        self._wake.set()

    async def run(self) -> None:
        """Refresh the local snapshot until cancelled."""
        succeeded = pass_recorder()
        if profile_mode() != MODE_ADMIN:
            # In the other modes the process's own configuration decides, and
            # publishing would replace it.
            logger.info(
                "operation profiling control loop is idle",
                extra={
                    "event": "agent_profiling_control_idle",
                    "mode": profile_mode(),
                },
            )
            while True:
                await asyncio.sleep(IDLE_INTERVAL_S)
                succeeded()
        try:
            while True:
                interval = await self._refresh_once()
                if interval != ERROR_INTERVAL_S:
                    succeeded()
                await self._wait(interval)
        except asyncio.CancelledError:
            logger.info(
                "operation profiling control loop stopped",
                extra={"event": "agent_profiling_control_stopped"},
            )
            raise

    async def _refresh_once(self) -> float:
        """Read the control state once, publish it, and say when to read again."""
        now = datetime.now(UTC)
        try:
            # First, so the snapshot describes the state after a lapsed run ended.
            await self._service.sweep(now=now)
            snapshot = await self._service.policy_snapshot(now=now)
        except asyncio.CancelledError:
            raise
        except Exception:
            # Fail closed: a continuous run has no deadline to end it. Suspending
            # keeps the applied revision, since the store refuses an older one.
            logger.warning(
                "operation profiling control read failed; pausing collection",
                exc_info=True,
                extra={"event": "agent_profiling_control_read_failed"},
            )
            policy_store().suspend()
            return ERROR_INTERVAL_S
        # A stopped run is named in the snapshot only as ``last_stopped_run``.
        run = snapshot.get("run") if snapshot.get("run_active") else None
        published = self._publish(run, revision=int(snapshot.get("revision") or 0))
        # An unusable descriptor: retry soon rather than ignore a Start for long.
        if run is not None and published.run is None:
            return ERROR_INTERVAL_S
        return ACTIVE_INTERVAL_S if published.run is not None else IDLE_INTERVAL_S

    def _publish(self, run: Mapping[str, Any] | None, *, revision: int) -> ControlState:
        """Publish the configuration the control row states at ``revision``."""
        if run is None:
            return policy_store().publish(
                ControlState(mode=MODE_ADMIN, config_version=revision, run=None)
            )
        parsed = _descriptor_for_run(run)
        if parsed is None:
            logger.warning(
                "operation profiling run descriptor is unusable; not collecting",
                extra={
                    "event": "agent_profiling_run_descriptor_unusable",
                    "run_id": str(run.get("run_id") or ""),
                },
            )
            return policy_store().publish(
                ControlState(mode=MODE_ADMIN, config_version=revision, run=None)
            )
        return policy_store().publish(
            ControlState(mode=MODE_ADMIN, config_version=revision, run=parsed)
        )

    async def _wait(self, interval: float) -> None:
        """Sleep the interval, cut short by :meth:`wake`."""
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=interval)
        except TimeoutError:
            return
        self._wake.clear()


def _descriptor_for_run(run: Mapping[str, Any]) -> ProfilingRun | None:
    """The run through the collector's own parser, or ``None`` when that refuses it."""
    expires_at = run.get("expires_at")
    if isinstance(expires_at, datetime):
        expires_at_text = expires_at.astimezone(UTC).isoformat()
    else:
        expires_at_text = str(expires_at or "")
    descriptor: dict[str, Any] = {
        "run_id": str(run.get("run_id") or ""),
        "operations": [str(item) for item in run.get("operations") or ()],
        "expires_at": expires_at_text,
        "config_version": run.get("config_version", 1),
        "max_operations": run.get("max_operations", 100),
        "target": dict(run.get("target") or {}),
        "admission_instances": [dict(item) for item in run.get("admission_instances") or ()],
    }
    if run.get("continuous") is True:
        if "expires_at" not in run:
            return None
        descriptor.update(continuous=True, expires_at=run.get("expires_at"), max_operations=0)
    try:
        return parse_profile_run(
            json.dumps(descriptor),
            allow_continuous=True,
            source=SOURCE_ADMIN,
        )
    except Exception:
        return None
