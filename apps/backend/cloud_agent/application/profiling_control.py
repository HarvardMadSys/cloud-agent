"""The Admin-facing lifecycle of an operation-measurement experiment.

The server owns time: every read re-decides "is this still running" from the clock, so a
missed sweep or a restart cannot extend a timed run. ``on`` means the stored
configuration names an unexpired experiment, not that every process has applied it. The
budget is a per-producer allowance, not a deployment-wide cap.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.profiling_control import (
    CONTROL_REFUSED_INVALID,
    TERMINAL_LIFECYCLES,
    ControlCommandResult,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent_shared.operation_profiling import profile_mode

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

OPERATION_TERMINAL_OPEN = "terminal.open"
OPERATION_FILES_LIST = "files.list"
OPERATION_FILES_OPEN = "files.open"

#: What each checkbox selects, in the measurement contract's own operation names.
SELECTABLE_OPERATIONS: dict[str, tuple[str, ...]] = {
    "terminal_open": (OPERATION_TERMINAL_OPEN,),
    "file_access": (OPERATION_FILES_LIST, OPERATION_FILES_OPEN),
}

KNOWN_OPERATIONS = frozenset(
    operation for group in SELECTABLE_OPERATIONS.values() for operation in group
)


MIN_DURATION_SECONDS = 60
MAX_DURATION_SECONDS = 30 * 60

#: How many root operations *one process* selects in a timed run.
DEFAULT_MAX_OPERATIONS = 100

#: ``unavailable`` and ``unmanaged`` are distinct from ``off``: a deployment that cannot be
#: controlled must not look like one that chose not to collect.
STATUS_OFF = "off"
STATUS_ON = "on"
STATUS_UNAVAILABLE = "unavailable"
STATUS_UNMANAGED = "unmanaged"

#: Run ids appear in Admin URL path segments, so they must survive URL decoding.
_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")

MAX_RUN_ID_CHARS = 128
MAX_REQUEST_ID_CHARS = 128


@dataclass(frozen=True)
class StartRequest:
    """One validated Start."""

    request_id: str
    expected_revision: int
    operations: tuple[str, ...]
    host: str | None
    duration_seconds: int | None
    actor_id: str | None

    def fingerprint(self) -> str:
        """The content fingerprint that makes a retry idempotent, whoever retries."""
        body = {
            "action": "start",
            "operations": sorted(self.operations),
            "host": self.host or "",
            "duration_seconds": self.duration_seconds,
        }
        return _fingerprint(body)


@dataclass(frozen=True)
class StopRequest:
    """One validated Stop."""

    request_id: str
    run_id: str
    actor_id: str | None
    reason: str = "stopped"

    def fingerprint(self) -> str:
        """Return the content fingerprint that makes a repeated Stop idempotent."""
        return _fingerprint({"action": "stop", "run_id": self.run_id, "reason": self.reason})


@dataclass(frozen=True)
class Refusal:
    """A Start or Stop this service declined before opening a transaction."""

    reason: str
    detail: str


class ProfilingControlService:
    """Start, stop and describe one deployment's measurement experiment."""

    def __init__(
        self,
        *,
        store: Storage,
        deployment: str,
    ) -> None:
        """Bind the service to one deployment's namespace, which never comes from a request."""
        self._control = store.profiling_control
        self._deployment = deployment

    @property
    def deployment(self) -> str:
        """Return the namespace this service commands."""
        return self._deployment

    def validate_start(
        self,
        *,
        request_id: str,
        expected_revision: int,
        operations: Sequence[str],
        host: str | None,
        duration_seconds: int | None,
        actor_id: str | None,
        known_hosts: Sequence[str] | None,
    ) -> StartRequest | Refusal:
        """Return a Start this service will attempt, or why it will not.

        Whether the deployment can accept it is answered under the control row's lock.
        """
        wanted = (request_id or "").strip()
        if not wanted or len(wanted) > MAX_REQUEST_ID_CHARS:
            return Refusal(CONTROL_REFUSED_INVALID, "request_id is required and bounded")
        if expected_revision < 0:
            return Refusal(CONTROL_REFUSED_INVALID, "expected_revision must not be negative")
        if (
            duration_seconds is not None
            and not MIN_DURATION_SECONDS <= duration_seconds <= MAX_DURATION_SECONDS
        ):
            return Refusal(
                CONTROL_REFUSED_INVALID,
                f"duration_seconds must be between {MIN_DURATION_SECONDS} and "
                f"{MAX_DURATION_SECONDS}",
            )
        selected = tuple(str(item).strip() for item in operations)
        selected = tuple(dict.fromkeys(item for item in selected if item))
        if not selected:
            return Refusal(CONTROL_REFUSED_INVALID, "select at least one operation")
        unknown = sorted(item for item in selected if item not in KNOWN_OPERATIONS)
        if unknown:
            return Refusal(CONTROL_REFUSED_INVALID, f"unknown operation: {unknown[0]}")
        target = (host or "").strip() or None
        if target is not None and known_hosts is not None and target not in set(known_hosts):
            # It would select nothing.
            return Refusal(CONTROL_REFUSED_INVALID, f"unknown host: {target}")
        return StartRequest(
            request_id=wanted,
            expected_revision=int(expected_revision),
            operations=selected,
            host=target,
            duration_seconds=duration_seconds,
            actor_id=actor_id,
        )

    def validate_stop(
        self, *, request_id: str, run_id: str, actor_id: str | None, reason: str = "stopped"
    ) -> StopRequest | Refusal:
        """Return a Stop this service will attempt, or why it will not."""
        wanted = (request_id or "").strip()
        if not wanted or len(wanted) > MAX_REQUEST_ID_CHARS:
            return Refusal(CONTROL_REFUSED_INVALID, "request_id is required and bounded")
        target = (run_id or "").strip()
        if not target or len(target) > MAX_RUN_ID_CHARS or not _RUN_ID_PATTERN.fullmatch(target):
            return Refusal(CONTROL_REFUSED_INVALID, "run_id is not a valid experiment id")
        return StopRequest(
            request_id=wanted, run_id=target, actor_id=actor_id, reason=reason or "stopped"
        )

    def build_run(
        self, request: StartRequest, *, now: datetime
    ) -> tuple[dict[str, Any], datetime | None]:
        """Return the immutable manifest a Start creates, and the instant it expires."""
        expires_at = (
            now + timedelta(seconds=request.duration_seconds)
            if request.duration_seconds is not None
            else None
        )
        run_id = f"admin-{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        manifest = {
            "run_id": run_id,
            "operations": list(request.operations),
            "target": {"host": request.host} if request.host else {},
            "expires_at": expires_at,
            "config_version": 1,
            "max_operations": DEFAULT_MAX_OPERATIONS if expires_at is not None else 0,
            **({"continuous": True} if expires_at is None else {}),
            # Producers' budgets are merged in as they report.
            "admission_instances": [],
        }
        return manifest, expires_at

    async def start(self, request: StartRequest, *, now: datetime) -> ControlCommandResult:
        """Create and activate one experiment."""
        manifest, _expires_at = self.build_run(request, now=now)
        return await self._control.start_run(
            deployment=self._deployment,
            request_id=request.request_id,
            fingerprint=request.fingerprint(),
            expected_revision=request.expected_revision,
            run=manifest,
            actor_id=request.actor_id,
            now=now,
        )

    async def stop(self, request: StopRequest, *, now: datetime) -> ControlCommandResult:
        """Stop one experiment, if it is the one in force."""
        return await self._control.stop_run(
            deployment=self._deployment,
            request_id=request.request_id,
            fingerprint=request.fingerprint(),
            run_id=request.run_id,
            actor_id=request.actor_id,
            now=now,
            reason=request.reason,
        )

    async def sweep(self, *, now: datetime) -> list[str]:
        """End an experiment whose deadline has passed, or that can record nothing."""
        control = await self._control.get_control_state(deployment=self._deployment)
        if control is None or not control.get("current_run_id"):
            return []
        run_id = str(control["current_run_id"])
        run = await self._control.get_run(run_id=run_id)
        if run is None:
            logger.warning(
                "agent_profiling_control_run_missing",
                extra={
                    "event": "agent_profiling_control_run_missing",
                    "deployment": self._deployment,
                    "run_id": run_id,
                },
            )
            return []
        if run["expires_at"] is None or run["expires_at"] > now:
            return await self._end_if_only_startups(run, now=now)
        result = await self._control.expire_run(deployment=self._deployment, run_id=run_id, now=now)
        if result.applied:
            logger.info(
                "agent_profiling_run_expired",
                extra={
                    "event": "agent_profiling_run_expired",
                    "deployment": self._deployment,
                    "run_id": run_id,
                    "revision": result.revision,
                },
            )
            return [run_id]
        return []

    # COMPAT(remove-after=2027-01-31): no run in force was started by a release that measured
    # startups.
    async def _end_if_only_startups(self, run: Mapping[str, Any], *, now: datetime) -> list[str]:
        """End a run that names startups and nothing else, which can record nothing."""
        if set(run["operations"]) != {"attempt.startup"}:
            return []
        run_id = str(run["run_id"])
        result = await self.stop(
            StopRequest(
                request_id=f"only-startups-{run_id}"[:MAX_REQUEST_ID_CHARS],
                run_id=run_id,
                actor_id=None,
                reason="every turn records its own startup",
            ),
            now=now,
        )
        return [run_id] if result.applied else []

    async def policy_snapshot(self, *, now: datetime) -> dict[str, Any]:
        """Return what a producer acts on: the revision and the run in force.

        Every host and sync loop reads this every few seconds, so it leaves out the stored
        sample count, a scan that grows without bound for a continuous run.
        """
        control, run = await self._current()
        return {
            "deployment": self._deployment,
            "revision": int(control["revision"]) if control is not None else 0,
            "run": _run_payload(run, now=now),
            "run_active": run is not None,
        }

    async def _current(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Read the control row, and the run it names when it names one."""
        control = await self._control.get_control_state(deployment=self._deployment)
        run: dict[str, Any] | None = None
        if control is not None and control.get("current_run_id"):
            run = await self._control.get_run(run_id=str(control["current_run_id"]))
        return control, run

    async def control_snapshot(self, *, now: datetime) -> dict[str, Any]:
        """Return everything the Admin control card needs in one answer."""
        control, run = await self._current()
        revision = int(control["revision"]) if control is not None else 0
        stopped_run: dict[str, Any] | None = None
        stored = 0
        if control is not None and control.get("current_run_id"):
            stored = await self._control.count_stored_measurements(
                run_id=str(control["current_run_id"])
            )
        elif control is not None:
            # Context for the page, never the run in force.
            stopped_run = await self._last_stopped_run(control)
        status = self.effective_status(control=control, run=run, now=now)
        return {
            "deployment": self._deployment,
            "mode": profile_mode(),
            "revision": revision,
            "configured": control is not None,
            "server_time": now,
            "status": status,
            "run": _run_payload(run, now=now),
            "run_active": run is not None,
            "last_stopped_run": _run_payload(stopped_run, now=now),
            "stored_samples": stored,
            "budget_scope": "unlimited"
            if run is not None and run.get("expires_at") is None
            else "producer_instance",
            "budget_note": (
                "Continuous collection until Disable, with bounded export queues."
                if run is not None and run.get("expires_at") is None
                else "max_operations is per root producer process, not a deployment-wide "
                "cap; a run on two replicas may admit up to that number on each"
            ),
            "sync_note": (
                "this switch reaches the control plane, runners and sandbox managers through a "
                "background sync, which normally takes about 30 seconds; a measurement "
                "that already started is not affected"
            ),
            "operations": {
                "selectable": {
                    group: list(names) for group, names in SELECTABLE_OPERATIONS.items()
                },
                "all": sorted(KNOWN_OPERATIONS),
            },
            "bounds": {
                "min_duration_seconds": MIN_DURATION_SECONDS,
                "max_duration_seconds": MAX_DURATION_SECONDS,
            },
        }

    async def _last_stopped_run(self, control: Mapping[str, Any]) -> dict[str, Any] | None:
        """Return the experiment the last Stop ended, until a new one replaces it."""
        run_id = control.get("last_stopped_run_id")
        if not run_id:
            return None
        return await self._control.get_run(run_id=str(run_id))

    def effective_status(
        self,
        *,
        control: Mapping[str, Any] | None,
        run: Mapping[str, Any] | None,
        now: datetime,
    ) -> str:
        """Return what the deployment is configured to do right now.

        ``unavailable`` means there is no control row: runtime control was never enabled.
        """
        if control is None:
            return STATUS_UNAVAILABLE
        if run is None:
            return STATUS_OFF
        expires_at = run.get("expires_at")
        if expires_at is not None and expires_at <= now:
            return STATUS_OFF
        lifecycle = str(run.get("lifecycle") or "")
        if lifecycle in TERMINAL_LIFECYCLES:
            return STATUS_OFF
        return STATUS_ON


POLICY_SNAPSHOT_MAX_AGE_S = 1.0


@dataclass(frozen=True)
class _PolicyRead:
    """One read of the configuration in force: whose, when it began, and its result."""

    deployment: str
    started: float
    task: asyncio.Future[dict[str, Any]]

    def failed(self) -> bool:
        """Whether the read has ended without an answer to share."""
        return self.task.done() and (self.task.cancelled() or self.task.exception() is not None)


class PolicySnapshots:
    """This process's latest :meth:`ProfilingControlService.policy_snapshot`, shared for a second.

    Hosts that ask within :data:`POLICY_SNAPSHOT_MAX_AGE_S` of one read share it, and those
    that ask while it is in flight wait for it. An answer that old is harmless: it is a
    configuration, not a permission, a timed run ends on the host at its absolute expiry,
    and a Start or Stop this process accepts drops the shared read.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._read: _PolicyRead | None = None

    async def read(self, service: ProfilingControlService, *, now: datetime) -> dict[str, Any]:
        """``service``'s policy snapshot, from a read begun within the last second if any.

        A read that failed is not shared.
        """
        started = self._clock()
        current = self._read
        if (
            current is None
            or current.deployment != service.deployment
            or started - current.started >= POLICY_SNAPSHOT_MAX_AGE_S
            or current.failed()
        ):
            current = _PolicyRead(
                deployment=service.deployment,
                started=started,
                task=asyncio.ensure_future(service.policy_snapshot(now=now)),
            )
            self._read = current
        # Shielded: an ask whose host hung up must not cancel the others' read.
        return await asyncio.shield(current.task)

    def invalidate(self) -> None:
        """Forget the shared read, so the next ask reads the database."""
        self._read = None


def _run_payload(run: Mapping[str, Any] | None, *, now: datetime) -> dict[str, Any] | None:
    """Return one experiment as the control card reads it."""
    if run is None:
        return None
    expires_at = run.get("expires_at")
    remaining = max(0, int((expires_at - now).total_seconds())) if expires_at else 0
    return {
        "run_id": run["run_id"],
        "operations": list(run.get("operations") or ()),
        "target": dict(run.get("target") or {}),
        "expires_at": expires_at,
        "continuous": expires_at is None,
        "started_at": run.get("started_at") or run.get("created_at"),
        "stopped_at": run.get("stopped_at"),
        "stop_reason": run.get("stop_reason"),
        "lifecycle": run.get("lifecycle"),
        "source": run.get("source"),
        "created_by": run.get("created_by"),
        "control_revision": run.get("control_revision"),
        "seconds_remaining": remaining,
    }


def _fingerprint(body: Mapping[str, Any]) -> str:
    """Return the canonical content hash of one command."""
    encoded = json.dumps(dict(body), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
