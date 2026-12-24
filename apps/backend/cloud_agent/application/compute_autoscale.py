"""Durable autoscaling of the CloudLab or Chameleon server pool.

The controller observes queue and Host state from Postgres and only queues the
existing durable compute operations. Every decision that can create or retire a
machine is fenced by the policy and runtime generations.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent.application import compute_pool_readiness as readiness
from cloud_agent.application.compute_clock import moment as _moment
from cloud_agent.application.compute_pool_failures import (
    FAILED_SERVERS,
    FAILURE_PAUSE,
    MAX_FAILED_SERVERS,
    counted_failures,
    failed_servers,
    kept_failures,
    last_failure,
)
from cloud_agent.application.running_turn_exceptions import running_turn_exceptions_may_exist
from cloud_agent.deployment.operational_health import deliver_event
from cloud_agent.domain.chameleon import DEFAULT_CHAMELEON_NODE_TYPES
from cloud_agent.domain.compute import fingerprint
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.schemas.capacity_protocol import FRESH_AFTER_SECONDS
from cloud_agent.schemas.compute import CloudLabDefaults
from cloud_agent.settings import integer_setting

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from cloud_agent.ports.compute_resources import ComputeResourceRepository
    from cloud_agent.ports.host_pool import HostPoolRepository

logger = get_logger(__name__)

_GIB = 1024**3
_MIN_SLOTS = 2
_MAX_SLOTS = 128
_IN_FLIGHT = frozenset({"queued", "running", "retry_wait"})
_NEEDS_RESOLUTION = frozenset({"blocked", "unknown", "failed"})
_PROVIDER_LABELS = {"cloudlab": "CloudLab", "chameleon": "Chameleon"}
_LIVE_MEMBER_STATES = frozenset({"provisioning", "active", "retiring", "blocked"})
_CAPACITY_MEMBER_STATES = frozenset({"provisioning", "active", "blocked"})
#: Refusals of a queued action that only mean the autoscaler's view was stale:
#: the policy or its runtime moved on, and the next pass decides again.
_STALE_VIEW = frozenset({ConflictCode.AUTOSCALING_RUNTIME_CONFLICT, ConflictCode.REVISION_CONFLICT})


def desired_slots_v1(snapshot: object) -> tuple[int | None, str | None]:
    """Return the v1 concurrency limit: two logical CPUs and 4 GiB per turn.

    25% of the CPUs and 8 GiB are reserved for the host. Partial telemetry is no
    evidence for raising a limit.
    """
    if not isinstance(snapshot, dict):
        return None, "capacity_missing"
    logical = snapshot.get("cpu_logical_count")
    memory = snapshot.get("memory_total_bytes")
    if (
        isinstance(logical, bool)
        or not isinstance(logical, int)
        or logical <= 0
        or isinstance(memory, bool)
        or not isinstance(memory, int)
        or memory <= 0
    ):
        return None, "capacity_incomplete"
    cpu_slots = logical * 3 // 8
    memory_slots = (memory - 8 * _GIB) // (4 * _GIB)
    desired = min(cpu_slots, memory_slots, _MAX_SLOTS)
    if desired < _MIN_SLOTS:
        return None, "capacity_below_minimum"
    return desired, None


def _seconds(policy: Mapping[str, Any], key: str) -> float:
    return max(0.0, float(policy.get(key) or 0))


def _autoscale_gate(
    members: list[dict[str, Any]], *, enabled: bool, active_host: Any
) -> tuple[str | None, str | None, dict[str, Any], dict[str, Any] | None]:
    """Decide whether a blocker or an in-flight operation holds this poll.

    Returns the blocker code and message, the decision to record, and the
    member whose operation is still in flight. A server that is leaving holds nothing up, however
    long its provider takes to confirm it: it takes no work any more, and it counts toward the
    maximum until it is confirmed gone.
    """
    live = [
        member
        for member in members
        if member.get("state") != "released" and not member.get("leaving")
    ]

    def acquire(states: frozenset[str]) -> dict[str, Any] | None:
        return next((m for m in live if m.get("latest_acquire_state") in states), None)

    def retire(states: frozenset[str], kinds: set[str]) -> dict[str, Any] | None:
        return next(
            (
                m
                for m in live
                if m.get("latest_retire_kind") in kinds and m.get("latest_retire_state") in states
            ),
            None,
        )

    acquiring = acquire(_IN_FLIGHT)
    in_flight = acquiring or retire(_IN_FLIGHT, {"retire"})
    if not enabled:
        return None, None, {"action": "disabled"}, in_flight
    if active_host is not None:
        code = "placement_pinned"
        message = "Set server placement to Automatic before enabling autoscaling."
    elif (failed := acquire(_NEEDS_RESOLUTION)) is not None:
        code = f"acquire_{failed['latest_acquire_state']}"
        message = (
            "An autoscaled acquisition needs administrator resolution before another "
            "server can be created."
        )
    elif (failed := retire(_NEEDS_RESOLUTION, {"retire", "discard"})) is not None:
        code = f"retire_{failed['latest_retire_state']}"
        message = (
            "An autoscaled retirement needs administrator resolution before another "
            "server can be created."
        )
    elif in_flight is not None:
        decision = {
            "action": "acquire_in_progress" if acquiring else "retire_in_progress",
            "allocation_id": in_flight["allocation_id"],
        }
        return None, None, decision, in_flight
    else:
        return None, None, {"action": "steady"}, None
    return code, message, {"action": "blocked", "reason": code}, in_flight


def _host_slot_target(
    host: Mapping[str, Any], now: datetime, sampled_at: datetime | None
) -> tuple[int | None, str | None]:
    """The slot limit one owned host's fresh capacity sample supports, or its blocker."""
    blocker: str | None = None
    target: int | None = None
    heartbeat_at = _moment(host.get("last_heartbeat_at"))
    if host.get("status") != "online" or not host.get("enrolled"):
        blocker = "host_not_ready"
    elif host.get("launch_error"):
        blocker = "host_launch_error"
    elif heartbeat_at is None or (now - heartbeat_at).total_seconds() > FRESH_AFTER_SECONDS:
        blocker = "host_heartbeat_stale"
    elif sampled_at is None:
        blocker = "capacity_missing"
    elif (now - sampled_at).total_seconds() > FRESH_AFTER_SECONDS:
        blocker = "capacity_stale"
    else:
        target, blocker = desired_slots_v1(host.get("capacity_snapshot"))
    return target, blocker


@dataclass(frozen=True)
class _Plan:
    """What a pass does to the pool's size, and the decision administrators read."""

    decision: dict[str, Any]
    action: Literal["grow", "shrink"] | None = None
    #: The member to release although turns wait.
    release: str | None = None


def _hold(code: str, message: str) -> _Plan:
    """No growth although it is wanted, with the reason."""
    return _Plan({"action": "hold", "code": code, "message": message})


def _grow(action: str, silent: set[str]) -> _Plan:
    decision: dict[str, Any] = {"action": action}
    if silent:
        minutes = int(readiness.MEMBER_GRACE.total_seconds() // 60)
        decision["message"] = (
            f"A server has not reported for {minutes} minutes and no longer counts."
        )
    return _Plan(decision, "grow")


def _without_growth(plan: _Plan, failures: Mapping[str, Any]) -> tuple[str, str, _Plan]:
    """The blocker of a pool whose servers fail, and its plan without a new server."""
    reason = str(failures[FAILED_SERVERS].get("reason") or "").rstrip(".")
    message = (
        f"{failed_servers(failures)} servers in a row failed before they were ready, and the pool "
        "adds no more. "
        + (f"Why the last one failed: {reason}. " if reason else "")
        + "Check its account, node types and profile at the provider. To let it try again, save "
        "a change to its settings, or turn auto-scaling off and on."
    )
    if plan.action == "grow" or plan.release is not None:
        plan = _Plan({"action": "blocked", "reason": FAILED_SERVERS})
    return FAILED_SERVERS, message, plan


def _reporting(slot_status: list[dict[str, Any]]) -> set[str]:
    """The members whose Hosts report now."""
    return {item["allocation_id"] for item in slot_status if item["silent_since"] is None}


def _with_readiness(slot_status: list[dict[str, Any]], state: str) -> set[str]:
    return {item["allocation_id"] for item in slot_status if item["readiness"] == state}


def _staying(members: list[dict[str, Any]]) -> set[str]:
    """The pool's capacity, without members moving out: those serve while they are replaced."""
    return {
        str(member["allocation_id"])
        for member in members
        if member.get("state") in _CAPACITY_MEMBER_STATES and not member.get("moving_out")
    }


def _minimum(policy: Mapping[str, Any]) -> int:
    return max(0, int(policy.get("min_hosts") or 0))


def _unconfirmed(members: list[dict[str, Any]]) -> str:
    """How many servers only wait for their release to be confirmed, for the pool at its maximum.

    Their provider may still have them and charge for them.
    """
    count = sum(bool(m.get("leaving")) and m.get("state") == "retiring" for m in members)
    if not count:
        return ""
    return (
        " One of them is a server whose release its provider has not confirmed."
        if count == 1
        else f" {count} of them are servers whose release their provider has not confirmed."
    )


def _slot_limit_hold(slot_status: list[dict[str, Any]]) -> _Plan | None:
    """Wait for a member whose slots may soon serve the queue, and for a first confirmed limit."""
    states = {item["readiness"] for item in slot_status} - {readiness.SILENT}
    if readiness.SETTLING in states:
        return _hold(
            "server_settling",
            "Turns wait, but a server was just added, restarted or updated. The pool first waits "
            "for its slots.",
        )
    if states and readiness.READY not in states:
        return _hold(
            "slots_unconfirmed",
            "Turns wait, but no server of the pool has a confirmed slot limit.",
        )
    return None


def _empty_and_short(
    hosts: list[dict[str, Any]], slot_status: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The reporting members that hold nothing and have no storage for a new sandbox."""
    reporting = _reporting(slot_status)
    return [
        host
        for host in hosts
        if str(host.get("allocation_id")) in reporting
        and host.get("new_sandbox_error")
        and not _holds_work(host)
    ]


def _holds_work(host: Mapping[str, Any]) -> bool:
    return bool(int(host.get("slots_used") or 0) or int(host.get("retained_groups") or 0))


def _plan_under_load(
    policy: Mapping[str, Any],
    *,
    short: list[dict[str, Any]],
    release: str | None,
    slot_status: list[dict[str, Any]],
    silent: set[str],
    live: int,
    minimum: int,
    maximum: int,
    leaving: str,
    has_template: bool,
    cooling_down: bool,
    waited: timedelta,
) -> _Plan:
    """Whether the pool grows for the turns that wait, or what holds it back."""
    # A server that was short of storage before its first chat shows that the next one would be
    # too, and the pool would add them up to its maximum. One that filled up later does not.
    unused = next((host for host in short if not host.get("held_sandboxes")), None)
    if unused is not None:
        return _hold(
            "server_short_of_storage",
            f"Turns wait, but the server {unused['host']} is below the storage reserve for new "
            "sandboxes and has not finished a turn since it joined the pool. Another one could be "
            "the same, so the pool adds none. Free storage on it, lower the reserve, or choose a "
            "server type with a larger disk and remove this server.",
        )
    sustain = _seconds(policy, "scale_up_sustain_seconds")
    sustained = waited >= timedelta(seconds=sustain)
    unconfirmed = _slot_limit_hold(slot_status)
    if live >= maximum:
        full = f"Turns wait, but the pool is at its maximum number of servers ({maximum}).{leaving}"
        if not short:
            return _hold("at_maximum", full)
        idle = next((h for h in short if str(h["allocation_id"]) == release), short[0])
        full += f" The server {idle['host']} runs nothing and has no storage for a new sandbox."
        if release is None or unconfirmed is not None or cooling_down or not sustained:
            return _hold("at_maximum", f"{full} Free storage on it, or remove it.")
        return replace(_hold("at_maximum", full), release=release)
    # Pressure must not fan out a pool before its first member shows a safe applied
    # slot limit: allow one probe above a zero minimum until then.
    if unconfirmed is not None:
        return unconfirmed
    if not has_template and live - len(silent) >= max(minimum, 1):
        return _hold(
            "no_server_admits",
            "Turns wait, but no server of the pool can take new chats yet.",
        )
    if cooling_down:
        return _hold(
            "cooldown", "Turns wait. The pool can add a server once its cooldown has ended."
        )
    if not sustained:
        return _hold(
            "not_sustained",
            f"Turns wait. The pool adds a server once they have waited {sustain:.0f} seconds.",
        )
    return _grow("scale_up_pressure", silent)


class CloudLabAutoscaler:
    """Reconcile the one durable autoscaling policy on every compute-worker poll."""

    def __init__(
        self,
        *,
        repository: ComputeResourceRepository,
        host_pool: HostPoolRepository,
        expected_deployment_sha: str | None = None,
        alert: Callable[[str, dict[str, str]], Awaitable[None]] = deliver_event,
    ) -> None:
        self.repository = repository
        self.alert = alert
        self.host_pool = host_pool
        self.expected_deployment_sha = (
            os.environ.get("AGENT_DEPLOYMENT_SHA", "")
            if expected_deployment_sha is None
            else expected_deployment_sha
        ).strip()

    async def reconcile(self) -> None:
        """Persist timers/status, size ready hosts, and queue at most one action."""
        state = await self.repository.get_cloudlab_autoscaling()
        policy = state["policy"]
        runtime = state["runtime"]
        members = list(state.get("members") or [])
        observation = await self.host_pool.autoscaling_observation(
            expected_deployment_sha=self.expected_deployment_sha,
            max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
            running_turn_exceptions=running_turn_exceptions_may_exist(),
        )
        now = _moment(observation.get("observed_at")) or datetime.now(UTC)
        enabled = bool(policy.get("enabled"))
        active_host = observation.get("active_host")
        # Also while the pool is off: a server it already has takes no work until its slot limit
        # is confirmed. Only growth and release stop.
        sizing = active_host is None

        slot_status = await self._size_owned_hosts(
            members=members,
            hosts=list(observation.get("hosts") or []),
            now=now,
            apply=sizing,
            expected_policy_revision=int(policy["revision"]),
            expected_runtime_generation=int(runtime["generation"]),
        )
        readiness.record_readiness(
            slot_status,
            members=members,
            hosts=list(observation.get("hosts") or []),
            runtime=runtime,
            now=now,
            sizing=sizing,
        )
        runnable = int(observation["runnable_new_group_jobs"])
        # A turn in claim backoff is no demand for a new Host, but the pool is not idle.
        idle_queue = runnable + int(observation["backoff_new_group_jobs"]) == 0
        # A restore that fails again and again is retried for ever, so it does not keep the pool
        # from being idle, neither while it waits nor while it runs. It keeps one server, or each
        # retry would add one and the pool would release it again.
        keep = max(_minimum(policy), int(bool(observation["repeated_restores"])))
        pressure = int(observation["unmatched_new_group_jobs"])

        pressure_since = (_moment(runtime.get("pressure_since")) or now) if pressure else None
        owned_idle = self._all_owned_capacity_idle(
            members,
            list(observation.get("hosts") or []),
            silent=_with_readiness(slot_status, readiness.SILENT),
        )
        idle = idle_queue and pressure == 0 and owned_idle
        idle_since = (_moment(runtime.get("idle_since")) or now) if idle else None
        cooldown_until = _moment(runtime.get("cooldown_until"))

        failures = counted_failures(runtime.get("last_decision") or {}, members)
        failed_at = last_failure(failures)
        paused_until = [cooldown_until, failed_at + FAILURE_PAUSE if failed_at else None]
        blocker_code, blocker_message, decision, in_flight = _autoscale_gate(
            members, enabled=enabled, active_host=active_host
        )
        plan = _Plan(decision)
        if enabled and blocker_code is None and in_flight is None:
            plan = self._plan(
                policy,
                members=members,
                hosts=list(observation.get("hosts") or []),
                keep=keep,
                slot_status=slot_status,
                has_template=bool(observation["autoscaling_template_hosts"]),
                now=now,
                pressure_since=pressure_since,
                idle_since=idle_since,
                cooling_down=any(until is not None and until > now for until in paused_until),
                last_failed=failed_at is not None,
            )
        if enabled and blocker_code is None and failed_servers(failures) >= MAX_FAILED_SERVERS:
            blocker_code, blocker_message, plan = _without_growth(plan, failures)

        updates = {
            "pressure_since": pressure_since,
            "idle_since": idle_since,
            "cooldown_until": cooldown_until,
            "last_decision": {**plan.decision, **failures},
            "blocker_code": blocker_code,
            "blocker_message": blocker_message,
            "queue_pressure": pressure,
            "slot_status": slot_status,
        }
        # Also the controller heartbeat administrators see, so written every pass.
        updated = await self._update_runtime(runtime, updates)
        if updated is None:
            return
        counted = failed_servers(failures)
        if failed_servers(runtime.get("last_decision")) < MAX_FAILED_SERVERS <= counted:
            await self._report_failed_servers(policy, counted)
        if plan.action == "grow":
            await self._queue_scale_up(policy=policy, runtime=updated, decision=plan.decision)
        elif plan.release is not None:
            await self._queue_scale_down(
                policy=policy,
                runtime=updated,
                allocation_id=plan.release,
                action="release_short_of_storage",
            )
        elif plan.action == "shrink":
            candidate = self._scale_down_candidate(
                members, observation.get("hosts") or [], slot_status, minimum=keep
            )
            if candidate is not None:
                await self._queue_scale_down(
                    policy=policy,
                    runtime=updated,
                    allocation_id=str(candidate["allocation_id"]),
                )

    @staticmethod
    def _plan(
        policy: Mapping[str, Any],
        *,
        members: list[dict[str, Any]],
        hosts: list[dict[str, Any]],
        keep: int,
        slot_status: list[dict[str, Any]],
        has_template: bool,
        now: datetime,
        pressure_since: datetime | None,
        idle_since: datetime | None,
        cooling_down: bool,
        last_failed: bool,
    ) -> _Plan:
        """What the pool needs once nothing blocks it and no action of its own is in flight."""
        # A silent member is still leased, so it counts toward the maximum, but it runs nothing.
        silent = _with_readiness(slot_status, readiness.SILENT)
        live = sum(member.get("state") in _LIVE_MEMBER_STATES for member in members)
        staying = _staying(members)
        capacity = len(staying - silent)
        minimum = _minimum(policy)
        maximum = max(minimum, int(policy.get("max_hosts") or minimum))

        leaving = _unconfirmed(members)

        # Minimum capacity bypasses demand sustain and cooldown, never the gates above.
        if capacity < minimum:
            below = f"The pool has fewer working servers than its minimum ({minimum}), but "
            if live >= maximum:
                return _hold(
                    "at_maximum",
                    below + f"it is at its maximum number of servers ({maximum}).{leaving}",
                )
            # What failed the last one may fail the next at once.
            if cooling_down and last_failed:
                return _hold(
                    "cooldown_after_failure",
                    below + "its last new server failed. It waits for its cooldown, and at least "
                    "a minute, before it adds another.",
                )
            return _grow("scale_up_minimum", silent)
        if pressure_since is not None:
            short = _empty_and_short(hosts, slot_status)
            unusable = CloudLabAutoscaler._scale_down_candidate(
                members, hosts, slot_status, minimum=keep, of=short
            )
            return _plan_under_load(
                policy,
                short=short,
                release=str(unusable["allocation_id"])
                if unusable and policy.get("scale_down_enabled")
                else None,
                slot_status=slot_status,
                silent=silent,
                live=live,
                minimum=minimum,
                maximum=maximum,
                leaving=leaving,
                has_template=has_template,
                cooling_down=cooling_down,
                waited=now - pressure_since,
            )
        idle_long_enough = idle_since is not None and now - idle_since >= timedelta(
            seconds=_seconds(policy, "scale_down_idle_seconds")
        )
        # Those that must keep the pool at ``keep`` servers have to report now.
        shrinks = (
            bool(policy.get("scale_down_enabled"))
            and len(staying & _reporting(slot_status)) > keep
            and idle_long_enough
            and not cooling_down
        )
        return _Plan({"action": "steady"}, "shrink" if shrinks else None)

    async def _size_owned_hosts(
        self,
        *,
        members: list[dict[str, Any]],
        hosts: list[dict[str, Any]],
        now: datetime,
        apply: bool,
        expected_policy_revision: int,
        expected_runtime_generation: int,
    ) -> list[dict[str, Any]]:
        by_allocation = {
            str(host["allocation_id"]): host
            for host in hosts
            if host.get("allocation_id") is not None
        }
        status: list[dict[str, Any]] = []
        for member in members:
            if member.get("state") not in _CAPACITY_MEMBER_STATES:
                continue
            allocation_id = str(member["allocation_id"])
            host = by_allocation.get(allocation_id)
            if host is None:
                if apply:
                    fenced = await self.repository.apply_cloudlab_autoscaling_slot_target(
                        expected_revision=expected_policy_revision,
                        expected_generation=expected_runtime_generation,
                        allocation_id=allocation_id,
                        host=None,
                        target_slots=None,
                        capacity_sampled_at=None,
                        capacity_snapshot=None,
                    )
                    missing_blocker = fenced.get("blocker_code") or "host_not_ready"
                else:
                    missing_blocker = "host_not_ready"
                status.append(
                    {
                        "allocation_id": allocation_id,
                        "host": member.get("host"),
                        "desired_slots": member.get("slots_desired"),
                        "applied_slots": member.get("slots_total"),
                        "blocker_code": missing_blocker,
                    }
                )
                continue
            host_name = str(host["host"])
            desired = host.get("slots_desired")
            applied = host.get("slots_total")
            sampled_at = _moment(host.get("capacity_sampled_at"))
            target, blocker = _host_slot_target(host, now, sampled_at)

            if not apply and blocker is None:
                blocker = "autoscaling_inactive"
            if apply:
                fenced = await self.repository.apply_cloudlab_autoscaling_slot_target(
                    expected_revision=expected_policy_revision,
                    expected_generation=expected_runtime_generation,
                    allocation_id=allocation_id,
                    host=host_name,
                    target_slots=target if blocker is None else None,
                    capacity_sampled_at=sampled_at,
                    capacity_snapshot=(
                        host.get("capacity_snapshot")
                        if isinstance(host.get("capacity_snapshot"), dict)
                        else None
                    ),
                )
                desired = fenced.get("slots_desired", desired)
                applied = fenced.get("slots_total", applied)
                if fenced.get("blocker_code") is not None:
                    blocker = str(fenced["blocker_code"])
                elif blocker is None and fenced.get("outcome") == "awaiting_host_apply":
                    blocker = "awaiting_host_apply"
                elif blocker is None and fenced.get("outcome") != "ready":
                    blocker = "autoscaling_slot_fence_refused"
            status.append(
                {
                    "allocation_id": allocation_id,
                    "host": host_name,
                    "desired_slots": desired,
                    "applied_slots": applied,
                    "blocker_code": blocker,
                }
            )
        return sorted(status, key=lambda item: (item["allocation_id"], item.get("host") or ""))

    @staticmethod
    def _all_owned_capacity_idle(
        members: list[dict[str, Any]], hosts: list[dict[str, Any]], *, silent: set[str]
    ) -> bool:
        """Whether nothing is left on any server but restores that failed again and again.

        What a silent server still holds cannot end, so it does not count.
        """
        by_allocation = {
            str(host["allocation_id"]): host
            for host in hosts
            if host.get("allocation_id") is not None
        }
        for member in members:
            allocation_id = str(member["allocation_id"])
            if member.get("state") not in _CAPACITY_MEMBER_STATES or allocation_id in silent:
                continue
            host = by_allocation.get(allocation_id)
            if host is None:
                return False
            repeated = int(host.get("repeated_restores") or 0)
            if (
                int(host.get("slots_used") or 0) > repeated
                or int(host.get("retained_groups") or 0) > repeated
            ):
                return False
        return True

    @staticmethod
    def _scale_down_candidate(
        members: list[dict[str, Any]],
        hosts: list[dict[str, Any]],
        slot_status: list[dict[str, Any]],
        *,
        minimum: int,
        of: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """The idle member to release first, of all ``hosts`` or only ``of`` some."""
        # Releasing a server needs answers from its Host, and a release that stops for
        # attention stops the pool.
        reporting = _reporting(slot_status)
        # One without room for a new sandbox keeps its own chats, but does not stand in for
        # another server.
        full = {str(host.get("allocation_id")) for host in hosts if host.get("new_sandbox_error")}
        ready = (_with_readiness(slot_status, readiness.READY) & _staying(members)) - full
        unsized = _with_readiness(slot_status, readiness.UNSIZED)
        active = {
            str(member["allocation_id"]): member
            for member in members
            if member.get("state") == "active"
            and str(member["allocation_id"]) in reporting
            and member.get("latest_operation_state") not in _IN_FLIGHT
        }
        candidates = [
            host
            for host in (hosts if of is None else of)
            if str(host.get("allocation_id")) in active
            and not bool(host.get("drain_fence_active"))
            and not _holds_work(host)
            # One that takes chats, or may soon, goes only while enough others take them.
            and (
                str(host["allocation_id"]) in unsized
                or len(ready - {str(host["allocation_id"])}) >= minimum
            )
        ]
        if not candidates:
            return None
        # Shed one that takes no chats first, then the newest idle member, preserving older
        # stable capacity.
        return max(
            candidates,
            key=lambda host: (
                str(host["allocation_id"]) in unsized,
                str(host["allocation_id"]) not in ready,
                _moment(active[str(host["allocation_id"])].get("created_at"))
                or datetime.min.replace(tzinfo=UTC),
            ),
        )

    async def _report_failed_servers(self, policy: Mapping[str, Any], count: int) -> None:
        """Alert once that the pool stopped; a failed delivery does not stop the pass."""
        details = {
            "provider": str(policy.get("provider_id") or "cloudlab"),
            "reason": f"{count} servers in a row failed before they were ready",
        }
        logger.warning("compute_pool_failed_servers", extra=details)
        try:
            await self.alert("compute_pool_failed_servers", details)
        except Exception as exc:
            logger.warning(
                "compute_alert_delivery_failed",
                extra={
                    "event": "compute_pool_failed_servers",
                    "error_type": type(exc).__name__,
                },
            )

    async def _queue_scale_up(
        self,
        *,
        policy: Mapping[str, Any],
        runtime: Mapping[str, Any],
        decision: dict[str, Any],
    ) -> None:
        policy_revision = int(policy["revision"])
        generation = int(runtime["generation"])
        provider_id = str(policy.get("provider_id") or "cloudlab")
        label = _PROVIDER_LABELS.get(provider_id, provider_id)
        request_id = f"autoscale:{provider_id}:up:{policy_revision}:{generation}"
        effective_configuration = dict(policy.get("configuration") or {})
        if provider_id == "chameleon":
            effective_configuration.setdefault("node_types", list(DEFAULT_CHAMELEON_NODE_TYPES))
        elif (
            "node_types" not in effective_configuration
            or "node_type_binding" not in effective_configuration
        ):
            defaults = CloudLabDefaults.model_validate(
                await self.repository.provider_defaults("cloudlab")
            )
            effective_configuration.setdefault("node_types", list(defaults.node_types))
            effective_configuration.setdefault("node_type_binding", defaults.node_type_binding)
        # Frozen per operation: changed defaults affect only the next allocation.
        supplied = dict(effective_configuration)
        # The adapter derives a name from the new allocation id.
        supplied.pop("name", None)
        supplied["credential_ref"] = policy["connection_id"]
        ssh_connection_id = await self.repository.sign_in_key()
        if ssh_connection_id:
            supplied["ssh_credential_ref"] = ssh_connection_id
            if supplied.get("host_key_source") == "known_hosts":
                supplied["ssh_known_hosts_ref"] = f"{ssh_connection_id}:known_hosts"
            else:
                supplied.pop("ssh_known_hosts_ref", None)
        parameters = {
            "trigger": "autoscaler",
            "policy_revision": policy_revision,
            "runtime_generation": generation,
            "provider_id": provider_id,
            "mode": "provision",
            "connection_id": policy["connection_id"],
            "ssh_connection_id": ssh_connection_id,
            "configuration": effective_configuration,
            "deployment_profiles": list(policy.get("deployment_profiles") or []),
            "sandbox_storage_path": policy.get("sandbox_storage_path"),
            "policy": policy.get("renewal_policy") or {},
        }
        allocation = {
            "name": f"{label} autoscale {generation}",
            "provider_id": provider_id,
            "mode": "provision",
            "connection_id": policy["connection_id"],
            "ssh_connection_id": ssh_connection_id,
            "management_mode": "manage",
            "lease_managed": True,
            "release_supported": True,
            "configuration": supplied,
            "deployment_profile": {},
            "policy": policy.get("renewal_policy") or {},
        }
        try:
            await self.repository.create_autoscale_allocation_operation(
                expected_revision=policy_revision,
                expected_generation=generation,
                request_id=request_id,
                fingerprint=fingerprint("acquire", parameters),
                allocation=allocation,
                parameters=parameters,
                requested_by="system:cloudlab-autoscaler",
                decision={**decision, **kept_failures(runtime)},
                cooldown_seconds=int(_seconds(policy, "cooldown_seconds")),
            )
        except ValueError as exc:
            await self._record_action_refusal(runtime, exc)

    async def _queue_scale_down(
        self,
        *,
        policy: Mapping[str, Any],
        runtime: Mapping[str, Any],
        allocation_id: str,
        action: str = "scale_down_idle",
    ) -> None:
        policy_revision = int(policy["revision"])
        generation = int(runtime["generation"])
        provider_id = str(policy.get("provider_id") or "cloudlab")
        request_id = f"autoscale:{provider_id}:down:{policy_revision}:{generation}"
        parameters = {
            "allocation_id": allocation_id,
            "trigger": "autoscaler",
            "policy_revision": policy_revision,
            "runtime_generation": generation,
        }
        try:
            await self.repository.queue_autoscale_retire(
                expected_revision=policy_revision,
                expected_generation=generation,
                allocation_id=allocation_id,
                request_id=request_id,
                fingerprint=fingerprint("retire", parameters),
                parameters=parameters,
                requested_by="system:cloudlab-autoscaler",
                decision={
                    "action": action,
                    "allocation_id": allocation_id,
                    **kept_failures(runtime),
                },
                cooldown_seconds=int(_seconds(policy, "cooldown_seconds")),
            )
        except ValueError as exc:
            await self._record_action_refusal(runtime, exc)

    async def _record_action_refusal(self, runtime: Mapping[str, Any], refused: ValueError) -> None:
        if isinstance(refused, StorageConflict) and refused.code in _STALE_VIEW:
            return
        code = re.sub(r"[^a-z0-9_]+", "_", str(refused).lower()).strip("_")[:64] or "action_refused"
        await self._update_runtime(
            runtime,
            {
                "pressure_since": _moment(runtime.get("pressure_since")),
                "idle_since": _moment(runtime.get("idle_since")),
                "cooldown_until": _moment(runtime.get("cooldown_until")),
                "last_decision": {"action": "blocked", "reason": code, **kept_failures(runtime)},
                "blocker_code": code,
                "blocker_message": (
                    "The autoscaling action was refused by the current durable policy or "
                    "resource inventory."
                ),
                "queue_pressure": int(runtime.get("queue_pressure") or 0),
                "slot_status": list(runtime.get("slot_status") or []),
            },
        )

    async def _update_runtime(
        self, runtime: Mapping[str, Any], updates: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        try:
            return await self.repository.update_cloudlab_autoscaling_runtime(
                expected_generation=int(runtime["generation"]), runtime=dict(updates)
            )
        except StorageConflict as exc:
            if exc.code is ConflictCode.AUTOSCALING_RUNTIME_CONFLICT:
                return None
            raise
