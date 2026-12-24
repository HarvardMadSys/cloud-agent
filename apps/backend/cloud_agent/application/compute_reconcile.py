"""Durable acquisition, deployment, renewal, and retirement steps.

Every side effect has a preceding checkpoint. A recovered acquisition is
queried, never blindly recreated. The execution lease fences database writes;
fixed resource identity and request parameters bound the external effects.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent.application.compute_acquisition import ComputeAcquisition
from cloud_agent.application.compute_clock import moment as _moment, now as _now
from cloud_agent.application.compute_creation_progress import missed_read
from cloud_agent.application.compute_diagnostic_values import (
    provider_diagnostic_result,
)
from cloud_agent.application.compute_passing_errors import (
    PASSING_ERRORS,
    PASSING_TRIES,
    passes,
    request_outstanding,
)
from cloud_agent.application.compute_release import EXPIRED_NOT_FOUND, ComputeRelease
from cloud_agent.application.compute_retirement import (
    RESOURCE_SCOPE_INCOMPLETE,
    ComputeRetirement,
)
from cloud_agent.application.compute_rotation import (
    ComputeRotation,
    host_release_blocks_rotation,
    load_host_release_for_allocations,
    newest_upgrade,
)
from cloud_agent.application.compute_setup import HostRelease, load_control_plane_host_release
from cloud_agent.application.compute_steps import OperationSteps
from cloud_agent.domain.compute import (
    CONNECTION_REJECTED,
    MOVE_OUT_RENEWAL_LEAD_SECONDS,
    RECLAIMED_QUIET_SECONDS,
    REJECTED_RECHECK_SECONDS,
    ComputeRefusal,
    bootstrap_reasons,
    fingerprint,
    move_out_window_seconds,
    observation_error_blocks,
    repeats_safely,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import (
    AcquireRequest,
    ExtendRequest,
    NodeObservation,
    OperationIntent,
    ProviderError,
    ResourceObservation,
    ResourceRef,
)
from cloud_agent.ports.external.host_bootstrap import (
    BootstrapIntent,
    BootstrapResult,
    DeploymentProfile,
)
from cloud_agent.providers.compute import compute_config
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host
from cloud_agent.schemas.compute import ExtendComputeRequest, RenewalPolicy
from cloud_agent_shared.shared_protocol import shared_deployment_capability

if TYPE_CHECKING:
    from cloud_agent.application.compute_resources import ComputeCommands
    from cloud_agent.ports.external.host_bootstrap import HostBootstrap
    from cloud_agent.ports.host_pool import HostPoolRepository

logger = get_logger(__name__)

_RELEASE_MUTATIONS = {"acquire", "import", "upgrade", "retire", "rotate", "discard"}
_RELEASE_ACTIVE = {"pending", "running", "waiting", "unknown"}
# Prepare can fail without draining. An administrator's retry clears the counter.
_RELEASE_ATTEMPTS = 3
# In an update's result while a deployment may have replaced the running Host and its outcome is
# not known. Such an update goes on with the Host offline, which may be that deployment's doing.
# In the parameters of the next release's update when it follows one that ended like that.
_ROLLOUT_UNANSWERED = "rollout_unanswered"
# A deployment drain fence normally lasts one rollout. One kept this long on a Host
# off the control plane's commit is reported: someone has to resume it.
_RELEASE_FENCE_ALERT_AFTER = timedelta(minutes=30)
# How long past its recorded deadline a missing resource is taken as ended.
_EXPIRY_GRACE = timedelta(minutes=10)
# How long an extension the provider neither applies nor refuses is awaited. The
# allocation's other operations wait meanwhile, so it then blocks.
_EXTENSION_CONFIRMATION = timedelta(minutes=10)
# An operation that found no node free checks again this often: each check asks the
# provider about every preferred node type.
_CAPACITY_RECHECK_SECONDS = 300
# A refusal for a retryable reason is tried again after 30 s, then twice as long
# after each further one with the same code at the same step, up to the cap.
_RETRY_FIRST_SECONDS = 30
_RETRY_BACKOFF_CAP_SECONDS = 600
#: A release that cannot stop its node's runner goes on by itself once Docker answers there. After
#: ``_FAILED_RUNS`` tries it alerts, because after a move somebody has to start Docker.
_RUNNER_NOT_STOPPED = "host_quiesce_failed"
#: The code of an error that no handler expected.
_INTERNAL_ERROR = "internal_error"
# So many failed runs stop an operation that may hold back its server's others:
# about 15 minutes of tries when nothing else happens in between.
_FAILED_RUNS = 6
# A move that keeps failing may keep its Host's claims paused, so it stops sooner.
_FAILED_MOVES = 3
# Unexpected errors further apart than this are counted on their own. It is longer
# than the longest wait between two tries of the same request.
_INTERRUPTIONS_APART = timedelta(hours=1)
# An ended server whose records the store keeps is tried again after 10 minutes,
# doubling per refusal for the same reason up to an hour: each try holds the
# runner-policy and compute-topology locks that every claim and heartbeat needs.
_ENDED_REMOVAL_RETRY = timedelta(minutes=10)
_ENDED_REMOVAL_RETRY_CAP = timedelta(hours=1)
# Renewals and reads of the running servers wait behind each try in a pass.
_ENDED_REMOVALS_PER_PASS = 5


class _Kept(NamedTuple):
    """An ended server's last refused removal: when, why, and how many in a row."""

    at: datetime
    reason: str
    refusals: int

    def wait(self) -> timedelta:
        doubled = _ENDED_REMOVAL_RETRY * 2 ** min(self.refusals - 1, 3)
        return min(doubled, _ENDED_REMOVAL_RETRY_CAP)


def _kept_again(kept: _Kept | None, now: datetime, reason: str) -> _Kept:
    """Count one more refusal; a different reason starts the wait over."""
    refusals = kept.refusals + 1 if kept is not None and kept.reason == reason else 1
    return _Kept(now, reason, refusals)


# How long a server released before its lease end stays listed once found gone, so an
# administrator sees the release through.
_RELEASED_KEPT_FOR = timedelta(hours=1)


def _end_is_behind(row: dict[str, Any], now: datetime) -> bool:
    """Whether an ended server's lease end has passed, or it was released an hour ago."""
    expires = _moment(row.get("expires_at"))
    if expires is not None and row.get("expiration_known") and expires <= now:
        return True
    released = _moment(row.get("release_committed_at"))
    if released is None:
        return False
    found_gone = _moment(row.get("observed_at"))
    # A provider that took long to confirm the release keeps the full hour too.
    since = released if found_gone is None else max(released, found_gone)
    return now - since >= _RELEASED_KEPT_FOR


def _retry_streak(operation: dict[str, Any], code: str) -> dict[str, Any]:
    """This refusal's place in the run of refusals with the same code at the same step."""
    previous = (operation.get("result") or {}).get("retry_streak")
    step = operation.get("step")
    if (
        isinstance(previous, dict)
        and previous.get("code") == code
        and previous.get("step") == step
        and isinstance(previous.get("count"), int)
    ):
        return {"code": code, "step": step, "count": previous["count"] + 1}
    return {"code": code, "step": step, "count": 1}


def _interruptions(operation: dict[str, Any]) -> dict[str, Any]:
    """This unexpected error's place among those that followed each other closely.

    Runs in between that waited or were refused do not start the count again: an operation can
    fail at one request, wait for its outcome, and fail there again.
    """
    now = _now()
    previous = (operation.get("result") or {}).get("interruptions") or {}
    last = _moment(previous.get("last_at"))
    recent = last is not None and now - last <= _INTERRUPTIONS_APART
    return {
        "count": int(previous.get("count") or 0) + 1 if recent else 1,
        "last_at": now.isoformat(),
    }


def _confirms_without_node_list(operation: dict[str, Any], exc: ProviderError) -> bool:
    """Whether this read lacks only the node list, and the operation needs only the lease end.

    An extension that was sent holds back the release that needs the list, so it must be
    confirmed or given up without it.
    """
    return (
        exc.code == RESOURCE_SCOPE_INCOMPLETE
        and exc.retryable
        and operation["kind"] == "extend"
        and bool((operation.get("result") or {}).get("extension_requested"))
    )


def _retry_delay(streak: dict[str, Any]) -> float:
    """The wait before the next try: doubling from the first, up to the cap."""
    exponent = min(int(streak["count"]) - 1, 16)
    return float(min(_RETRY_FIRST_SECONDS * 2**exponent, _RETRY_BACKOFF_CAP_SECONDS))


class ComputeReconciler:
    """Explicit workflows over narrow ports, without a generic workflow engine."""

    def __init__(
        self, *, commands: ComputeCommands, host_pool: HostPoolRepository, bootstrap: HostBootstrap
    ) -> None:
        self.commands = commands
        self.repository = commands.repository
        self.host_pool = host_pool
        self.bootstrap = bootstrap
        self.steps = OperationSteps(self.repository)
        self.rotation = ComputeRotation(self)
        self.release = ComputeRelease(self)
        self.acquisition = ComputeAcquisition(self)
        self.retirement = ComputeRetirement(self)
        self._move_out_reminded: set[str] = set()
        self._move_out_blocked_reported: set[str] = set()
        self._release_fenced_since: dict[str, datetime] = {}
        self._release_fence_reported: set[str] = set()
        # In memory: a restarted or second worker tries each once more, then waits again.
        self._ended_kept: dict[str, _Kept] = {}
        self._ended_tries = 0

    async def schedule(self) -> None:
        """Observe leases and submit renewals even while retirement is blocked."""
        now = _now()
        observation_seconds = compute_config.observation_seconds()
        snapshot = await self.repository.scheduling_inventory()
        present = {row["id"] for row in snapshot.allocations}
        self._ended_kept = {key: kept for key, kept in self._ended_kept.items() if key in present}
        release = await load_host_release_for_allocations(
            snapshot.allocations, load_control_plane_host_release
        )
        self._ended_tries = 0
        for row in snapshot.allocations:
            if row.get("observed_state") == "terminated":
                await self._lose_reclaimed_groups(row)
            if row.get("observed_state") in {"terminated", "absent"}:
                await self._remove_ended(row, now)
                continue
            operations = snapshot.operations.get(row["id"], [])
            # A rejected credential is most likely refused again: read hourly. An answered
            # read clears the refusal, and saving a new credential queues one at once.
            rejected = row.get("connection_status") == CONNECTION_REJECTED
            if row.get("external_id"):
                await self._queue_due_inspection(
                    row,
                    operations,
                    now,
                    REJECTED_RECHECK_SECONDS if rejected else observation_seconds,
                )
            if row.get("release_committed_at"):
                continue
            if release is not None and row.get("desired_state") == "present":
                await self._queue_host_release(row, operations, release, now)
            policy = RenewalPolicy.model_validate(row.get("policy") or {})
            expires = _moment(row.get("expires_at"))
            if expires is not None and row.get("expiration_known"):
                await self._report_blocked_move_out(row, policy, now, expires)
                await self._remind_unfinished_move_out(row, policy, now, expires)
            # A renewal refused for its credential would use up its request.
            if rejected or not policy.enabled or expires is None or not row.get("expiration_known"):
                continue
            # An extension is granted or given up before the move-out window opens, so a
            # granted one keeps the groups where they are.
            window = move_out_window_seconds(policy.model_dump())
            renew_before = max(
                policy.renew_before_seconds,
                window + MOVE_OUT_RENEWAL_LEAD_SECONDS if window else 0,
            )
            if row["management_mode"] != "manage" or expires - now > timedelta(
                seconds=renew_before
            ):
                continue
            lifecycle = snapshot.lifecycle_operations.get(row["id"], [])
            trigger = self.rotation.due(row, policy, lifecycle, now, expires)
            # A rollout already occupies this machine: do not start a replacement beside it.
            release_moving = host_release_blocks_rotation(operations, release)
            started = (
                trigger is not None
                and not release_moving
                and await self.rotation.start(row, trigger, expires)
            )
            await self.rotation.remind(row, lifecycle, now, expires)
            if (
                self.rotation.replaces_renewal(row, policy, now)
                and not release_moving
                and (started or await self.rotation.replaces_in_time(lifecycle, now, expires))
            ):
                # Replaced rather than extended while its move can finish in time.
                continue
            request_id = f"renew:{row['id']}:{int(expires.timestamp())}:{row['revision']}"
            if any(op["request_id"] == request_id for op in operations):
                continue
            request = ExtendComputeRequest(
                request_id=request_id,
                # Whole seconds: some providers report expirations only to the second.
                target_expires_at=(
                    now + timedelta(seconds=policy.extend_to_horizon_seconds)
                ).replace(microsecond=0),
                reason=policy.reason,
            )
            try:
                await self.commands.extend(row["id"], request, actor="compute-renewal")
            except (ComputeRefusal, ValueError):
                # Concurrent schedulers may have already persisted a fixed target.
                logger.warning("compute_renewal_not_submitted", extra={"allocation_id": row["id"]})

    async def _queue_due_inspection(
        self,
        row: dict[str, Any],
        operations: list[dict[str, Any]],
        now: datetime,
        observation_seconds: int,
    ) -> None:
        """Queue one read once the last observation is due and none is already queued."""
        observed = _moment(row.get("observed_at"))
        due = observed is None or (now - observed).total_seconds() >= observation_seconds
        active_inspect = any(
            op["kind"] in {"inspect", "acquire", "import"}
            and op["state"] in {"pending", "running", "waiting", "unknown"}
            for op in operations
        )
        if due and not active_inspect:
            slot = int(now.timestamp()) // observation_seconds
            await self.commands.queue_inspection(row, request_key=f"inspect:{row['id']}:{slot}")

    async def _report_blocked_move_out(
        self, row: dict[str, Any], policy: RenewalPolicy, now: datetime, expires: datetime
    ) -> None:
        """Alert once, inside the move-out window, when groups will stay with the machine."""
        window = move_out_window_seconds(policy.model_dump())
        if window == 0 or expires <= now or expires - now > timedelta(seconds=window):
            return
        key = f"{row['id']}:{int(expires.timestamp())}"
        if key in self._move_out_blocked_reported:
            return
        report = await self.repository.move_out_report(allocation_id=row["id"])
        if report["unmoved"] == 0:
            return
        if report["blocker"] is not None:
            reason = f"{report['blocker']}; {report['unmoved']} groups would stay"
        elif report["unmovable"]:
            reason = f"{report['unmovable']} of {report['unmoved']} groups cannot move"
        else:
            return
        self._move_out_blocked_reported.add(key)
        await self.steps.notify("compute_move_out_blocked", row, reason)

    async def _lose_reclaimed_groups(self, row: dict[str, Any]) -> None:
        """End the chats whose sandboxes went with a machine its provider reclaimed."""
        lost = await self.repository.lose_reclaimed_groups(
            allocation_id=row["id"], quiet_seconds=RECLAIMED_QUIET_SECONDS
        )
        if not lost:
            return
        await self.steps.notify("compute_groups_lost_with_server", row, f"{len(lost)} groups lost")

    async def _remove_ended(self, row: dict[str, Any], now: datetime) -> None:
        """Forget a server its provider confirms gone, once its end is behind it.

        The store's guards keep the records while anything still needs them, such as
        groups not yet marked lost, and a later pass tries again.
        """
        if self._ended_tries >= _ENDED_REMOVALS_PER_PASS or not _end_is_behind(row, now):
            return
        kept = self._ended_kept.get(row["id"])
        if kept is not None and now - kept.at < kept.wait():
            return
        self._ended_tries += 1
        try:
            await self.commands.remove_server(row["id"], expected_revision=row["revision"])
        except StorageConflict as exc:
            if exc.code in {ConflictCode.REVISION_CONFLICT, ConflictCode.ALLOCATION_NOT_FOUND}:
                # Changed or removed since this pass read it.
                return
            again = _kept_again(kept, now, exc.code.value)
            if again.refusals == 1:
                logger.info(
                    "compute_ended_server_kept",
                    extra={"allocation_id": row["id"], "reason": exc.code.value},
                )
            self._ended_kept[row["id"]] = again
            return
        except Exception as exc:
            # A failed removal must not hold up the servers still running.
            logger.warning(
                "compute_ended_server_removal_failed",
                extra={"allocation_id": row["id"], "error_type": type(exc).__name__},
            )
            self._ended_kept[row["id"]] = _kept_again(kept, now, type(exc).__name__)
            return
        self._ended_kept.pop(row["id"], None)
        logger.info("compute_ended_server_removed", extra={"allocation_id": row["id"]})

    async def _remind_unfinished_move_out(
        self, row: dict[str, Any], policy: RenewalPolicy, now: datetime, expires: datetime
    ) -> None:
        """Alert once when groups are still on a Host this close to its lease end."""
        if (
            move_out_window_seconds(policy.model_dump()) == 0
            or expires - now > timedelta(seconds=max(policy.stop_claims_before_seconds, 300))
            or expires <= now
        ):
            return
        key = f"{row['id']}:{int(expires.timestamp())}"
        if key in self._move_out_reminded:
            return
        remaining = await self.repository.unmoved_groups(allocation_id=row["id"])
        if remaining == 0:
            return
        self._move_out_reminded.add(key)
        await self.steps.notify("compute_move_out_unfinished", row, f"{remaining} groups not moved")

    async def execute(self, operation: dict[str, Any]) -> None:  # noqa: PLR0912 complexity baseline, #771
        """Execute one claimed operation; public diagnostics contain no remote output."""
        allocation: dict[str, Any] | None = None
        try:
            kind = operation["kind"]
            allocation = await self.repository.get_allocation(operation["allocation_id"])
            if allocation is None:
                raise ProviderError("allocation_not_found", "The allocation no longer exists")
            if kind in {"acquire", "import"}:
                await self.acquisition.acquire(operation, allocation)
            elif kind == "inspect":
                await self.inspect(operation, allocation)
                await self.steps.finish(
                    operation, "succeeded", "observed", "Resource state refreshed."
                )
            elif kind == "extend":
                await self._extend(operation, allocation)
            elif kind == "retire":
                await self.retirement.retire(operation, allocation)
            elif kind == "rotate":
                await self.rotation.rotate(operation, allocation)
            elif kind == "discard":
                await self.rotation.discard(operation, allocation)
            elif kind == "upgrade":
                await self._upgrade(operation, allocation)
            else:
                raise ProviderError("unsupported_operation", "Unknown compute operation")
        except (ProviderError, ComputeRefusal, ComputeSecretError) as exc:
            await self._refused(operation, allocation, exc)
        except StorageConflict as exc:
            # Any other error, a plain ValueError too, is unexpected: the worker settles it
            # through ``interrupted``.
            code = exc.code
            if code is ConflictCode.OPERATION_LEASE_LOST:
                return
            if code is ConflictCode.RESOURCE_IDENTITY_CHANGED and operation.get("allocation_id"):
                await self._hold_changed_identity(operation)
            message = "Resource state changed; inspect the operation before retrying."
            reason = {
                "code": "resource_state_conflict",
                "message": "Resource identity or state no longer matches this operation.",
            }
            result: dict[str, Any] = {}
            if code is ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED:
                message = "Autoscaling prerequisites changed before provider submission."
                reason = {
                    "code": str(code),
                    "message": "Revalidate autoscaling connections and retry.",
                }
                # An earlier create still unresolved may yet land: its hold stays.
                if not operation.get("result", {}).get("unresolved_creates"):
                    result["external_pending"] = False
            result["blocked_reasons"] = [reason]
            await self._report_stopped_discard(operation, str(code))
            await self.steps.finish(operation, "blocked", operation["step"], message, result=result)

    async def interrupted(self, operation: dict[str, Any], exc: Exception) -> None:
        """Settle a run that an unexpected error cut short.

        It runs again after the usual back-off when that is safe. At the ``_FAILED_RUNS``-th such
        error it stops as ``blocked``, so it holds nothing back and an administrator can retry it.
        A read holds nothing back and has nothing to retry by hand, so it goes on. Either way the
        alert is sent once. A node move stops at the ``_FAILED_MOVES``-th in its own way.
        """
        await self._note_interruption(operation)
        if not repeats_safely(operation):
            await self.steps.report_failing(operation, _INTERNAL_ERROR, "stopped as unknown")
            await self.steps.finish(
                operation,
                "unknown",
                operation["step"],
                "An internal error interrupted the operation. Its checkpoint is preserved for recovery.",
            )
            return
        interruptions = _interruptions(operation)
        count = interruptions["count"]
        if (
            operation["kind"] == "rotate"
            and count >= _FAILED_MOVES
            and await self._stop_move(operation, exc)
        ):
            return
        if count >= _FAILED_RUNS:
            await self.steps.report_failing(operation, _INTERNAL_ERROR, f"failed {count} times")
        if count >= _FAILED_RUNS and operation["kind"] not in {"inspect", "rotate"}:
            await self._stop_failing(
                operation,
                _INTERNAL_ERROR,
                f"An internal error interrupted this operation {count} times. Check the control "
                "plane's log, then retry it.",
            )
        else:
            await self.steps.wait(
                operation,
                operation["step"],
                "An internal error interrupted the operation. It is tried again from its last step.",
                result={
                    "interruptions": interruptions,
                    # A new count may alert again.
                    **(self.steps.untold(operation, _INTERNAL_ERROR) if count == 1 else {}),
                },
                retry=_retry_delay(interruptions),
            )

    async def _stop_move(self, operation: dict[str, Any], exc: Exception) -> bool:
        """Let the move resume its Host's claims if it may, alert and block; False if that fails.

        The move then waits and stops at its next error: as ``unknown`` it would hold back the
        server's reads and renewals, perhaps with claims paused.
        """
        try:
            await self.rotation.stop_for_attention(operation, exc)
        except Exception as error:
            logger.warning(
                "compute_rotation_not_stopped",
                extra={"operation_id": operation["id"], "error_type": type(error).__name__},
            )
            return False
        return True

    async def _stop_failing(
        self,
        operation: dict[str, Any],
        code: str,
        message: str,
        result: dict[str, Any] | None = None,
    ) -> None:
        """Stop an operation that keeps failing until an administrator retries it.

        A retry has all its tries again. ``external_pending`` stays as it is: a request may still
        be outstanding.
        """
        await self.steps.finish(
            operation,
            "blocked",
            operation["step"],
            message,
            result={
                **(result or {}),
                "blocked_reasons": [{"code": code, "message": message}],
                "interruptions": None,
                "retry_streak": None,
            },
        )

    async def _note_interruption(self, operation: dict[str, Any]) -> None:
        """Show the failed read on the server; the operation is settled even if this fails."""
        try:
            row = await self.repository.get_allocation(operation["allocation_id"])
            if row is not None and observation_error_blocks(row.get("observation_error")):
                # What the provider last answered still stops new sandboxes.
                return
            await self._record_failed_read(operation, _INTERNAL_ERROR)
        except Exception as exc:
            logger.warning(
                "compute_observation_error_not_recorded",
                extra={"operation_id": operation["id"], "error_type": type(exc).__name__},
            )

    async def _report_stopped_discard(self, operation: dict[str, Any], code: str) -> None:
        """Alert about a node that is not released: the move that gave it up may be cancelled."""
        if operation["kind"] == "discard":
            await self.steps.report_failing(operation, code, f"stopped: {code}")

    async def _record_failed_read(self, operation: dict[str, Any], code: str) -> None:
        """Record why a server could not be read; a failed move or update says nothing about it."""
        if operation.get("allocation_id") and operation["kind"] not in {"rotate", "upgrade"}:
            await self.repository.record_observation_error(
                allocation_id=operation["allocation_id"],
                message=code,
                **self.steps.fence(operation),
            )

    async def _hold_changed_identity(self, operation: dict[str, Any]) -> None:
        """Stop every claim of a server that answered under another identity."""
        await self._set_identity_hold(operation, operation["allocation_id"], "all_claims")

    async def _release_confirmed_identity(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> None:
        """End that pause once the store accepted a complete list: every known node is itself."""
        source = self._identity_source(allocation["id"])
        if any(hold["source_id"] == source for hold in allocation.get("holds") or []):
            await self._set_identity_hold(operation, allocation["id"], None)

    @staticmethod
    def _identity_source(allocation_id: str) -> str:
        return f"identity:{allocation_id}"

    async def _set_identity_hold(
        self, operation: dict[str, Any], allocation_id: str, scope: str | None
    ) -> None:
        await self.repository.set_admission_hold(
            allocation_id=allocation_id,
            purpose="lease_deadline",
            source_id=self._identity_source(allocation_id),
            scope=scope,
            **self.steps.fence(operation),
        )

    async def bootstrap_blocked(
        self,
        operation: dict[str, Any],
        reasons: tuple[str, ...],
        *,
        diagnostics: dict[str, str | int | bool] | None = None,
    ) -> None:
        """Block the operation because its Host did not deploy, with the provider's facts."""
        blocked = bootstrap_reasons(reasons)
        if not blocked:
            blocked = [
                {
                    "code": "bootstrap_not_ready",
                    "message": "Host deployment or readiness checks did not pass.",
                }
            ]
        result: dict[str, Any] = {"blocked_reasons": blocked}
        if diagnostics:
            error = ProviderError(
                "host_initialization_failed",
                "The resource is ready but host initialization did not pass.",
                diagnostics=diagnostics,
            )
            result.update(provider_diagnostic_result(error, operation, outcome="blocked"))
        await self.steps.finish(
            operation,
            "blocked",
            operation["step"],
            "Host deployment needs attention.",
            result=result,
        )

    async def _queue_host_release(
        self,
        row: dict[str, Any],
        operations: list[dict[str, Any]],
        release: HostRelease,
        now: datetime | None = None,
    ) -> None:
        """Queue one rollout when a host this control plane installed is not on its commit.

        The exact-SHA claim fence keeps such a host from taking new chats until then. An
        observation-only import has no deployment profile and is never upgraded. One rollout
        per release: only a release the host left since, or an update cancelled as superseded,
        is rolled out again, so a failed rollout never repeats itself. An offline Host waits
        until it is back, unless its last update may be why it is offline.
        """
        if not row.get("external_id"):
            return
        if row.get("observed_state") != "ready":
            return
        profile = row.get("deployment_profile") or {}
        if not profile.get("deployment_sha") or not profile.get("source_sha256"):
            return
        hosts = row.get("hosts") or []
        if len(hosts) != 1:
            return
        if hosts[0].get("drain_fence_active"):
            await self._report_release_fence(row, release, profile, now or _now())
            return
        self._release_fenced_since.pop(row["id"], None)
        if any(
            op.get("kind") in _RELEASE_MUTATIONS and op.get("state") in _RELEASE_ACTIVE
            for op in operations
        ):
            return
        request_id = f"host-release:{row['id']}:{release.sha}"
        last = newest_upgrade(operations)
        if last is not None:
            target = (last.get("parameters") or {}).get("deployment_sha")
            if target == release.sha and last.get("step") != "superseded":
                return
            # A server returns to an earlier commit after a rollback: a request of its own.
            request_id = f"{request_id}:{last['id']}"
        unanswered = bool(last and (last.get("result") or {}).get(_ROLLOUT_UNANSWERED))
        host = await self.host_pool.get_host(host=hosts[0]["host"])
        if host is None or not host.get("enrolled"):
            return
        if host.get("status") != "online" and not unanswered:
            return
        if self._on_release(host, profile, release):
            return
        parameters = {
            "allocation_id": row["id"],
            "deployment_sha": release.sha,
            **({_ROLLOUT_UNANSWERED: True} if unanswered else {}),
        }
        await self.repository.create_operation(
            request_id=request_id,
            fingerprint=fingerprint("upgrade", parameters),
            kind="upgrade",
            allocation_id=row["id"],
            parameters=parameters,
            requested_by="compute-host-release",
        )
        logger.info(
            "compute_host_release_queued",
            extra={"allocation_id": row["id"], "deployment_sha": release.sha},
        )

    @staticmethod
    def _on_release(host: dict[str, Any], profile: dict[str, Any], release: HostRelease) -> bool:
        """Whether the Host runs this release and its stored profile pins it."""
        return shared_deployment_capability(release.sha) in (host.get("capabilities") or []) and (
            profile.get("deployment_sha") == release.sha
            and profile.get("source_sha256") == release.digest
        )

    async def _report_release_fence(
        self,
        row: dict[str, Any],
        release: HostRelease,
        profile: dict[str, Any],
        now: datetime,
    ) -> None:
        """Alert once when a deployment drain fence keeps a Host off this release."""
        host = await self.host_pool.get_host(host=row["hosts"][0]["host"])
        if host is None or not host.get("enrolled") or self._on_release(host, profile, release):
            self._release_fenced_since.pop(row["id"], None)
            return
        since = self._release_fenced_since.setdefault(row["id"], now)
        key = f"{row['id']}:{release.sha}"
        if now - since < _RELEASE_FENCE_ALERT_AFTER or key in self._release_fence_reported:
            return
        self._release_fence_reported.add(key)
        await self.steps.notify(
            "compute_host_release_blocked", row, "deployment drain fence active"
        )

    async def _upgrade(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:  # noqa: PLR0912 complexity baseline, #771
        """Deploy this control plane's host bundle and record that release."""
        release = load_control_plane_host_release()
        target = (operation.get("parameters") or {}).get("deployment_sha")
        if release is not None and target and release.sha != target:
            # Not a refusal: the newer control plane queues its own update.
            await self.steps.finish(
                operation,
                "cancelled",
                "superseded",
                "A newer control-plane release replaced this update; the Host is updated to it instead.",
                result={"superseded_by": release.sha},
            )
            return
        if release is None or release.sha != target:
            raise ProviderError(
                "automatic_release_mismatch",
                "The Host bundle does not match the running control-plane release.",
            )
        if allocation.get("desired_state") != "present" or allocation.get("release_committed_at"):
            await self.steps.finish(
                operation, "succeeded", "skipped", "This server is no longer managed."
            )
            return
        if len(allocation.get("nodes") or []) != 1 or not allocation.get("deployment_profile"):
            raise ProviderError(
                "unsupported_node_count",
                "This deployment profile supports one node.",
            )
        profile = DeploymentProfile.model_validate(allocation["deployment_profile"])
        observation = await self.inspect(operation, allocation)
        if observation.state != "ready" or len(observation.nodes) != 1:
            await self.steps.wait(
                operation,
                "waiting_for_resource",
                "Waiting for the server to be ready before updating its host.",
            )
            return
        allocation = await self.steps.allocation(allocation["id"])
        node = allocation["nodes"][0]
        registered = await self.acquisition.registered_node(
            operation, allocation, node, observation.nodes[0]
        )
        if registered is None:
            return
        intent = self.bootstrap_intent(operation, allocation, node)
        host = await self.host_pool.get_host(host=intent.host)
        if host is None or not host.get("enrolled"):
            await self.steps.wait(
                operation,
                "waiting_for_heartbeat",
                "Waiting for the Host to register before updating it.",
            )
            return
        if host.get("drain_fence_active"):
            await self.steps.wait(
                operation,
                "waiting_for_drain",
                "Waiting for the current deployment drain to finish.",
                retry=60,
            )
            return
        # Sent as bytes: the stored profile records this release only once the Host runs it,
        # so a failed rollout can still restore the stored bundle.
        release_profile = profile.model_copy(
            update={"source_sha256": release.digest, "deployment_sha": release.sha}
        )
        advertises = shared_deployment_capability(release.sha) in (host.get("capabilities") or [])
        if not advertises:
            unanswered = bool(
                operation.get("result", {}).get(
                    _ROLLOUT_UNANSWERED,
                    (operation.get("parameters") or {}).get(_ROLLOUT_UNANSWERED),
                )
            )
            if host.get("status") != "online" and not unanswered:
                await self.steps.wait(
                    operation,
                    "waiting_for_heartbeat",
                    "Waiting for the Host to be online before updating it.",
                )
                return
            if not operation.get("result", {}).get("deployed"):
                await self.steps.checkpoint(operation, "deploying", {_ROLLOUT_UNANSWERED: True})
                deployed = await self.bootstrap.deploy(
                    registered,
                    release_profile,
                    intent,
                    None,
                    prerequisites=False,
                    reenroll=False,
                    resume=unanswered,
                    bundle=release.bundle,
                )
                if not deployed.ready:
                    await self._recover_failed_release(
                        operation, registered, profile, intent, deployed
                    )
                    return
                await self.steps.checkpoint(operation, "verifying_host", {"deployed": True})
            readiness = await self.bootstrap.readiness(registered, release_profile, intent)
            if not readiness.ready:
                await self._recover_failed_release(
                    operation, registered, profile, intent, readiness
                )
                return
            await self.steps.checkpoint(operation, "verifying_host", {_ROLLOUT_UNANSWERED: None})
            host = await self.host_pool.get_host(host=intent.host)
            if (
                host is None
                or host.get("status") != "online"
                or not host.get("enrolled")
                or shared_deployment_capability(release.sha) not in (host.get("capabilities") or [])
            ):
                await self.steps.wait(
                    operation,
                    "waiting_for_heartbeat",
                    "Waiting for the Host to advertise the control-plane release.",
                    retry=15,
                )
                return
        await self.require_fresh_host(host)
        await self.repository.advance_host_release(
            allocation_id=allocation["id"],
            previous_sha=profile.deployment_sha,
            previous_digest=profile.source_sha256,
            deployment_sha=release.sha,
            source_sha256=release.digest,
            source_bundle=release.bundle,
            release_bundle_path=str(release.path),
            **self.steps.fence(operation),
        )
        await self.steps.finish(
            operation,
            "succeeded",
            "ready",
            "Host is running the control-plane release.",
            result={"deployment_sha": release.sha, "blocked_reasons": []},
        )

    async def _recover_failed_release(
        self,
        operation: dict[str, Any],
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        deployed: BootstrapResult,
    ) -> None:
        """Retry a rollout that left the previous generation up; otherwise restore it."""
        reasons = deployed.blocked_reasons
        # Only an explicit dark host is restored: restoring one that still serves drains it.
        replaced = deployed.advertising is False
        if not replaced:
            if deployed.advertising is True:
                attempts = int(operation.get("result", {}).get("release_attempts") or 0) + 1
                if attempts < _RELEASE_ATTEMPTS:
                    await self.steps.wait(
                        operation,
                        "deploying",
                        "The rollout stopped before replacing the running generation.",
                        result={"release_attempts": attempts, _ROLLOUT_UNANSWERED: None},
                        retry=300,
                    )
                    return
            await self.bootstrap_blocked(operation, reasons)
            return
        if operation.get("result", {}).get("restore_attempted"):
            await self.bootstrap_blocked(operation, reasons)
            return
        await self.steps.checkpoint(
            operation, "restoring", {"restore_attempted": True, "deployed": False}
        )
        restored = await self.bootstrap.deploy(
            node, profile, intent, None, prerequisites=False, reenroll=False
        )
        if not restored.ready:
            await self.bootstrap_blocked(operation, restored.blocked_reasons or reasons)
            return
        await self.steps.finish(
            operation,
            "blocked",
            "restored",
            "The new release failed and the host is serving its previous release again.",
            result={"restored": True, _ROLLOUT_UNANSWERED: None},
        )

    async def require_fresh_host(self, host: dict[str, Any] | None) -> None:
        """Refuse to record a release the control plane cannot currently reach."""
        last = None if host is None else _moment(host.get("last_heartbeat_at"))
        if host is None or last is None or _now() - last > timedelta(seconds=90):
            raise ProviderError("host_stale", "The Host heartbeat is stale", retryable=True)
        sandbox_manager = sandbox_manager_for_host(host)
        try:
            if sandbox_manager is not None:
                await sandbox_manager.health()
                return
        except SandboxManagerError:
            pass
        raise ProviderError(
            "sandbox_manager_unreachable",
            "The control plane cannot reach the Host sandbox manager",
            retryable=True,
        )

    async def inspect(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> ResourceObservation:
        """Read the allocation from its provider and store what the read shows."""
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        try:
            observation = await provider.inspect(self.resource_ref(allocation))
        except ProviderError as exc:
            expired = self.expired_absence(allocation, exc)
            if expired is None:
                raise
            observation = expired
        try:
            await self.save_observation(operation, allocation, observation)
        except ProviderError as exc:
            if not _confirms_without_node_list(operation, exc):
                raise
            await self._record_failed_read(operation, exc.code)
        # An absence is also an answer: the provider accepted the credential.
        await self._record_account_answer(allocation, None)
        return observation

    async def _record_account_answer(
        self, allocation: dict[str, Any] | None, code: str | None
    ) -> None:
        """Keep on the provider account whether the provider refused its credential.

        ``code`` is None when the provider answered. Uses the revision read before the
        provider call, so a credential saved since is never marked by this answer. A
        storage failure here never replaces the observation or the operation's outcome.
        """
        if allocation is None or code not in {None, "credential_invalid"}:
            return
        refused = code is not None
        connection_id = allocation.get("connection_id")
        revision = allocation.get("connection_revision")
        if not connection_id or revision is None:
            return
        record = self.repository.reject_connection if refused else self.repository.accept_connection
        try:
            await record(connection_id=connection_id, revision=int(revision))
        except Exception as exc:
            logger.warning(
                "compute_account_answer_not_recorded",
                extra={
                    "connection_id": connection_id,
                    "refused": refused,
                    "error_type": type(exc).__name__,
                },
            )

    def expired_absence(
        self, allocation: dict[str, Any], exc: ProviderError
    ) -> ResourceObservation | None:
        """Treat a missing resource as ended only once its own recorded lease has run out.

        Absence alone never proves deletion: visibility or credentials can change.
        """
        expires = _moment(allocation.get("expires_at"))
        if (
            exc.code != "resource_visibility_unknown"
            or not allocation.get("expiration_known")
            or expires is None
            or _now() < expires + _EXPIRY_GRACE
        ):
            return None
        return ResourceObservation(
            ref=self.resource_ref(allocation),
            state="terminated",
            raw_state=EXPIRED_NOT_FOUND,
            observed_at=_now(),
            expires_at=expires,
            lease_known=True,
            scope_complete=True,
        )

    async def _extend(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        self.commands._require_managed(allocation, "extend")
        request = ExtendRequest.model_validate(
            {key: operation["parameters"][key] for key in ("target_expires_at", "reason")}
        )
        observation = await self.inspect(operation, allocation)
        if await self._extension_granted(operation, request, observation):
            return
        if observation.state == "terminated":
            raise ProviderError("resource_terminated", "The resource can no longer be renewed")
        if operation.get("result", {}).get("extension_requested"):
            # A known smaller deadline is a partial approval, not a reason to add more time.
            initial = _moment(operation.get("result", {}).get("extension_initial_expires_at"))
            progressed = (
                initial is not None
                and observation.expires_at is not None
                and observation.expires_at > initial
            )
            requested_at = datetime.fromisoformat(operation["result"]["extension_requested_at"])
            if operation.get("result", {}).get("extension_response_received") or progressed:
                await self.steps.finish(
                    operation,
                    "blocked",
                    "partial_extension",
                    "The provider approved a shorter lease than requested.",
                    result={
                        "external_pending": False,
                        "extension_requested": False,
                        "extension_response_received": False,
                        "actual_expires_at": observation.expires_at.isoformat()
                        if observation.expires_at
                        else None,
                    },
                )
            elif _now() - requested_at >= _EXTENSION_CONFIRMATION:
                # Stop holding the allocation's other work: the target is absolute, so a
                # retry may safely send the same request again.
                message = (
                    "The provider neither applied nor refused the extension. "
                    "Check the provider, then retry to request the same expiration."
                )
                await self.steps.finish(
                    operation,
                    "blocked",
                    "extension_unconfirmed",
                    message,
                    result={
                        "external_pending": False,
                        "extension_requested": False,
                        "extension_response_received": False,
                        "blocked_reasons": [{"code": "extension_unconfirmed", "message": message}],
                    },
                )
            else:
                await self.steps.wait(
                    operation,
                    "confirming_extension",
                    "Waiting to confirm the previous extension request.",
                    result={"external_pending": True},
                )
            return
        await self.steps.checkpoint(
            operation,
            "extending",
            {
                "extension_requested": True,
                "extension_requested_at": _now().isoformat(),
                "external_pending": True,
                "extension_response_received": False,
                "extension_initial_expires_at": observation.expires_at.isoformat()
                if observation.expires_at
                else None,
            },
        )
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        try:
            receipt = await provider.extend(self.resource_ref(allocation), request)
        except (ProviderError, ComputeSecretError) as exc:
            if getattr(exc, "code", "credential_unavailable") != "result_unknown":
                await self.steps.checkpoint(
                    operation,
                    "extension_rejected",
                    {"extension_requested": False, "external_pending": False},
                )
            raise
        await self.steps.checkpoint(
            operation,
            "confirming_extension",
            {"extension_response_received": receipt.outcome == "confirmed"},
        )
        observed = receipt.observation or await provider.inspect(self.resource_ref(allocation))
        await self.save_observation(operation, allocation, observed)
        if not await self._extension_granted(operation, request, observed):
            await self.steps.wait(
                operation,
                "confirming_extension",
                "Extension submitted; waiting for the actual expiration.",
                result={"external_pending": True},
            )

    async def _extension_granted(
        self, operation: dict[str, Any], request: ExtendRequest, observation: ResourceObservation
    ) -> bool:
        """Finish the extension if the observed lease end satisfies the request."""
        if observation.expires_at is None or not request.granted_by(observation.expires_at):
            return False
        await self.steps.finish(
            operation,
            "succeeded",
            "extended",
            "Provider confirmed the requested expiration.",
            result={
                "target_expires_at": request.target_expires_at.isoformat(),
                "actual_expires_at": observation.expires_at.isoformat(),
                "external_pending": False,
                "blocked_reasons": [],
            },
        )
        return True

    @staticmethod
    def _require_known_nodes(allocation: dict[str, Any], observation: ResourceObservation) -> None:
        """Refuse a read of a server being released unless it shows exactly the known nodes.

        A list without some of them is no changed identity: CloudLab lists every node only
        while the experiment is ready.
        """
        expected = {
            (node["provider_node_id"], node["instance_identity"])
            for node in allocation.get("nodes", [])
        }
        actual = {(node.provider_node_id, node.instance_identity) for node in observation.nodes}
        if observation.scope_complete and actual == expected:
            return
        if observation.scope_complete or not actual <= expected:
            raise ProviderError(
                "resource_identity_changed", "The allocation's complete node scope has changed"
            )
        # Nodes disappear from the list while a committed release is carried out.
        if not (allocation.get("release_committed_at") and observation.state == "pending"):
            raise ProviderError(
                RESOURCE_SCOPE_INCOMPLETE,
                "The provider does not list every node of this server now, as during a "
                "restart. The release needs the whole list.",
                retryable=observation.state != "failed",
            )

    async def save_observation(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> None:
        """Store a provider read, refusing one whose node scope changed under a release."""
        if allocation.get("desired_state") != "present" and observation.state != "terminated":
            self._require_known_nodes(allocation, observation)
        saved = await self.repository.observe_allocation(
            allocation_id=allocation["id"],
            observation={
                "external_id": observation.ref.external_id,
                "configuration": observation.ref.config,
                "observed_state": observation.state,
                "provider_state": observation.raw_state,
                "expires_at": observation.expires_at,
                "expiration_known": observation.lease_known,
                "scope_complete": observation.scope_complete,
                "nodes": [
                    {
                        "provider_node_id": node.provider_node_id,
                        "instance_identity": node.instance_identity,
                        "name": node.display_name,
                        "connection": node.connection.model_dump(mode="json")
                        if node.connection
                        else {},
                    }
                    for node in observation.nodes
                ],
            },
            **self.steps.fence(operation),
        )
        if (
            saved.get("observed_state") in {"terminated", "absent"}
            and observation.state != "terminated"
        ):
            # The resource's terminal proof stood.
            return
        if observation.state != "terminated" and observation.scope_complete:
            await self._release_confirmed_identity(operation, allocation)
            await self.retirement.node_list_was_whole(operation)
        policy = RenewalPolicy.model_validate(allocation.get("policy") or {})
        scope = None
        if observation.expires_at is not None:
            remaining = (observation.expires_at - _now()).total_seconds()
            if remaining <= policy.stop_claims_before_seconds:
                scope = "all_claims"
            elif remaining <= policy.stop_new_groups_before_seconds:
                scope = "new_groups"
        await self.repository.set_admission_hold(
            allocation_id=allocation["id"],
            purpose="lease_deadline",
            source_id=allocation["id"],
            scope=scope,
            **self.steps.fence(operation),
        )
        # Every claim stops here within the window, so another Host takes each chat's next
        # turn from its checkpoint and the move-out sweep hands over the idle groups.
        window = move_out_window_seconds(policy.model_dump())
        await self.repository.set_move_out_hold(
            allocation_id=allocation["id"],
            due=(
                window > 0
                and observation.expires_at is not None
                and (observation.expires_at - _now()).total_seconds() <= window
            ),
            **self.steps.fence(operation),
        )

    @staticmethod
    def resource_ref(allocation: dict[str, Any]) -> ResourceRef:
        """The provider's reference to the allocation's resource."""
        return ResourceRef(
            external_id=allocation["external_id"], config=allocation["configuration"]
        )

    @staticmethod
    def acquire_request(allocation: dict[str, Any]) -> AcquireRequest:
        """What the allocation asks its provider for."""
        return AcquireRequest(mode=allocation["mode"], config=allocation["configuration"])

    def operation_intent(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> OperationIntent:
        """The operation's identity and progress, as the provider sees it."""
        return OperationIntent(
            operation_id=operation["id"],
            allocation_id=allocation["id"],
            requested_at=operation["created_at"],
            request_fingerprint=operation["fingerprint"],
            acquisition=self.acquire_request(allocation),
            known_external_id=allocation.get("external_id"),
            submitted_at=_moment((operation.get("result") or {}).get("submitted_at")),
            unresolved_creates=int((operation.get("result") or {}).get("unresolved_creates") or 0),
            unresolved_names_vary=bool(
                (operation.get("result") or {}).get("unresolved_names_vary")
            ),
        )

    @staticmethod
    def node_observation(node: dict[str, Any]) -> NodeObservation:
        """A stored node, as the provider reported it."""
        return NodeObservation(
            provider_node_id=node["provider_node_id"],
            instance_identity=node["instance_identity"],
            display_name=node["name"],
            connection=node.get("connection") or None,
        )

    @staticmethod
    def bootstrap_intent(
        operation: dict[str, Any], allocation: dict[str, Any], node: dict[str, Any]
    ) -> BootstrapIntent:
        """Which Host to deploy on the node, and in which namespace."""
        # A node that took a Host over keeps that Host's name and namespace.
        return BootstrapIntent(
            operation_id=operation["id"],
            allocation_id=allocation["id"],
            node_id=node["id"],
            host=allocation.get("slot_host") or "compute-" + node["id"].replace("-", ""),
            namespace=allocation.get("slot_namespace"),
        )

    async def _refused(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any] | None,
        exc: ProviderError | ComputeRefusal | ComputeSecretError,
    ) -> None:
        """Record a provider's or the store's refusal of one operation, and when to retry it."""
        code = getattr(exc, "code", "credential_unavailable")
        retryable = bool(getattr(exc, "retryable", False))
        await self._record_failed_read(operation, code)
        if (
            code in {"resource_identity_changed", "machine_identity_changed"}
            and operation.get("allocation_id")
            and operation["kind"] not in {"rotate", "upgrade"}
        ):
            await self._hold_changed_identity(operation)
        streak = await self._finish_refusal(
            operation,
            exc,
            code,
            retryable=retryable,
            allocation=allocation,
        )
        # Once a run of refusals for the same reason, not on every retry.
        if streak is None or streak["count"] == 1:
            logger.warning(
                "compute_operation_needs_attention",
                extra={
                    "operation_id": operation["id"],
                    "kind": operation["kind"],
                    "step": operation.get("step"),
                    "reason": code,
                },
            )
        await self._record_account_answer(allocation, code)

    async def _finish_passing(
        self,
        operation: dict[str, Any],
        exc: ProviderError | ComputeRefusal | ComputeSecretError,
        code: str,
        allocation: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Try again after an error that usually passes; after too many in a row alert and stop.

        While a request is outstanding at the provider the operation alerts and goes on.
        """
        tries = int((operation.get("result") or {}).get(PASSING_ERRORS) or 0) + 1
        overdue = tries >= PASSING_TRIES
        told = str(exc).rstrip(".")
        if overdue:
            await self.steps.report_failing(operation, code, f"failed {tries} times: {code}")
        if overdue and not request_outstanding(operation, allocation):
            await self._stop_failing(
                operation,
                code,
                f"{told}. This happened {tries} times in a row. Check the server and its "
                "account, then retry.",
                provider_diagnostic_result(exc, operation, outcome="blocked"),
            )
            return None
        streak = {"count": tries}
        await self.steps.wait(
            operation,
            operation["step"],
            f"{told}. It is tried again by itself.",
            result={
                **provider_diagnostic_result(exc, operation, outcome="waiting"),
                "blocked_reasons": [{"code": code, "message": str(exc)}],
                PASSING_ERRORS: tries,
                "retry_streak": None,
                # A new run of them may alert again.
                **(self.steps.untold(operation, code) if tries == 1 else {}),
            },
            retry=_retry_delay(streak),
        )
        return streak

    async def _finish_refusal(
        self,
        operation: dict[str, Any],
        exc: ProviderError | ComputeRefusal | ComputeSecretError,
        code: str,
        *,
        retryable: bool,
        allocation: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Finish a refused operation; return its retry streak when it will be retried."""
        if passes(operation, code, retryable=retryable):
            return await self._finish_passing(operation, exc, code, allocation)
        provider_id = (allocation or {}).get("provider_id")
        streak: dict[str, Any] | None = None
        if code == "result_unknown" and operation["kind"] in {"extend", "retire"}:
            await self.steps.wait(
                operation,
                "confirming",
                "The provider outcome is being checked.",
                result={
                    "external_pending": True,
                    **provider_diagnostic_result(exc, operation, outcome="waiting"),
                },
            )
        elif code == "result_unknown" and repeats_safely(operation):
            streak = _retry_streak(operation, code)
            if operation["kind"] == "discard" and streak["count"] >= _FAILED_RUNS:
                await self._report_stopped_discard(operation, code)
                await self._stop_failing(
                    operation,
                    code,
                    "The provider did not confirm this node's release. Check the provider, then "
                    "retry it.",
                )
                return None
            await self.steps.wait(
                operation,
                operation["step"],
                "The provider's answer was lost. Its state is checked before another request."
                if operation["kind"] == "discard"
                else "Connection and deployment readiness will be checked again.",
                result={
                    **provider_diagnostic_result(exc, operation, outcome="waiting"),
                    "retry_streak": streak,
                },
                retry=_retry_delay(streak),
            )
        elif code == "result_unknown":
            await self.steps.finish(
                operation,
                "unknown",
                operation["step"],
                "The acquisition outcome is unknown. Identify the existing resource before continuing.",
                result=provider_diagnostic_result(exc, operation, outcome="unknown"),
            )
        else:
            streak = _retry_streak(operation, code) if retryable else None
            terminal_acquire = operation["kind"] == "acquire" and (
                code == "resource_terminated"
                or (
                    code == "resource_failed"
                    and operation.get("step") == "failed_resource_released"
                )
            )
            state = "failed" if terminal_acquire else "waiting" if retryable else "blocked"
            alert_again: dict[str, Any] = {}
            if code == _RUNNER_NOT_STOPPED and streak is not None:
                if streak["count"] == 1:
                    alert_again = self.steps.untold(operation, code)
                elif streak["count"] >= _FAILED_RUNS:
                    await self.steps.report_failing(operation, code, f"waits: {code}")
            held = missed_read(operation, code, provider_id) if retryable else None
            message, shown = held or (
                str(exc),
                {"blocked_reasons": [{"code": code, "message": str(exc)}], "transient_since": None},
            )
            if state == "blocked":
                await self._report_stopped_discard(operation, code)
            await self.steps.finish(
                operation,
                state,
                operation["step"],
                message,
                result={
                    **({"external_pending": False} if terminal_acquire else {}),
                    **provider_diagnostic_result(exc, operation, outcome=state),
                    **shown,
                    **alert_again,
                    **({"retry_streak": streak} if streak is not None else {}),
                },
                retry=None
                if streak is None
                else _CAPACITY_RECHECK_SECONDS
                if code == "capacity_unavailable"
                else _retry_delay(streak),
            )
        return streak
